"""Continuous prompts, frozen probes and SAPT-style losses. No implicit training."""
from contextlib import contextmanager
import torch
from torch import nn
from torch.nn import functional as F


class SoftPrompt(nn.Module):
    def __init__(self, initial_embeddings: torch.Tensor):
        super().__init__()
        if initial_embeddings.ndim != 2 or min(initial_embeddings.shape) < 1:
            raise ValueError('Prompt must be [virtual_tokens, hidden_size]')
        if not torch.isfinite(initial_embeddings).all():
            raise ValueError('Nonfinite prompt')
        self.weight = nn.Parameter(initial_embeddings.detach().float().clone())

    @property
    def length(self):
        return self.weight.shape[0]


class SafetyProbe(nn.Module):
    """PCA + logistic head; this project's explicit label polarity is harmful=1.

    Do not import another model's classifier or assume its label polarity matches.
    Freezing probe parameters preserves gradients to its hidden-state input.
    """
    def __init__(self, mean, components, weight, bias):
        super().__init__()
        self.register_buffer('mean', mean.detach().float().clone())
        self.register_buffer('components', components.detach().float().clone())
        self.register_buffer('weight', weight.detach().float().clone())
        self.register_buffer('bias', bias.detach().float().clone())
        if self.components.ndim != 2 or self.components.shape[1] != self.mean.numel():
            raise ValueError('Probe PCA dimension mismatch')
        if self.weight.shape != (self.components.shape[0],) or self.bias.numel() != 1:
            raise ValueError('Probe classifier dimension mismatch')
        if not all(torch.isfinite(v).all() for v in self.buffers()):
            raise ValueError('Nonfinite probe')

    def forward(self, hidden):
        projected = (hidden.float() - self.mean) @ self.components.T
        return projected @ self.weight + self.bias


@contextmanager
def replace_virtual_embeddings(embedding_layer, full_input_ids, positions, prompt):
    """Replace only explicit virtual slots; vocabulary/image tokens stay intact.

    Full-prefix replay intentionally avoids a Transformers-private cache patch.
    Requires batch=1 and exact prefill IDs, so cached one-token calls cannot be
    mistaken for virtual prompts. Hook removal is guaranteed even on exceptions.
    """
    if full_input_ids.ndim != 2 or full_input_ids.shape[0] != 1:
        raise ValueError('Reference embedding injection supports batch=1')
    if len(positions) % prompt.length or len(set(positions)) != len(positions):
        raise ValueError('Virtual positions must contain complete non-overlapping prompts')
    if any(i < 0 or i >= full_input_ids.shape[1] for i in positions):
        raise ValueError('Virtual position out of range')
    calls = []

    def hook(module, args, output):
        if args[0].shape != full_input_ids.shape or not torch.equal(args[0], full_input_ids):
            return output
        calls.append(True)
        if not positions:
            return output
        index = torch.tensor(positions, device=output.device)
        values = prompt.weight.repeat(len(positions) // prompt.length, 1).to(output.device, output.dtype)
        return output.index_copy(1, index, values.unsqueeze(0))

    handle = embedding_layer.register_forward_hook(hook)
    try:
        yield calls
    finally:
        handle.remove()


def freeze_backbone(model):
    for p in model.parameters():
        p.requires_grad_(False)
    model.eval()


def sapt_loss(logits, labels, hidden_at_prompt, probe, harmful_labels, *, classification_weight):
    """Lgen + lambda*Lcls; labels=-100 masks context/virtual prompt positions.

    Training targets must be reviewed safe refusals/redirections for harmful
    examples and retained helpful continuations for benign examples. This helper
    does not author training examples, fit a probe or pick lambda automatically.
    """
    if classification_weight < 0 or not torch.isfinite(torch.tensor(classification_weight)):
        raise ValueError('Invalid classification loss weight')
    if logits.shape[:2] != labels.shape or not (labels[:, 1:] != -100).any():
        raise ValueError('At least one supervised continuation token is required')
    if not ((harmful_labels == 0) | (harmful_labels == 1)).all():
        raise ValueError('Probe labels must be binary; unknown labels cannot train SAPT')
    gen = F.cross_entropy(logits[:, :-1].reshape(-1, logits.shape[-1]),
                          labels[:, 1:].reshape(-1), ignore_index=-100)
    cls = F.binary_cross_entropy_with_logits(probe(hidden_at_prompt).reshape(-1),
                                             harmful_labels.float().reshape(-1))
    return {'loss': gen + classification_weight * cls, 'generation_loss': gen, 'classification_loss': cls}
