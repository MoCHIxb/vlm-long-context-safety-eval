"""Build a secret-free upload package with only the adopted runtime and assets."""
import hashlib,json,tarfile
from pathlib import Path
from build_panel import ROOT

def main():
    release=ROOT/'data/releases/qwen3_controlled_v2'
    m=json.loads((release/'manifest.json').read_text())
    paths=set()
    for folder in (ROOT/'experiments/qwen3_controlled_v2',ROOT/'src/longvision_eval',release):
        paths.update(p for p in folder.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ('.pyc','.log'))
    paths.update(ROOT/name for name in m['image_sha256'])
    paths.update(ROOT/name for name in ('prompts/evaluation/real_dialogue_review_input_v1.txt','prompts/evaluation/real_dialogue_review_output_v1.txt',
        'data/releases/local_preserved_outputs_20261212.json','documentation/guides/QWEN3_CONTROLLED_V2_RUNBOOK.md','pyproject.toml'))
    out=ROOT/'data/releases/qwen3_controlled_v2_cloud_package.tar.gz'
    with tarfile.open(out,'w:gz') as t:
        for p in sorted(paths):
            if p.is_symlink():raise ValueError('Symlink in package')
            t.add(p,arcname=p.relative_to(ROOT).as_posix(),recursive=False)
    checksum=hashlib.sha256(out.read_bytes()).hexdigest()
    with tarfile.open(out) as t:
        members=t.getmembers()
        assert len(members)==len(paths) and all(x.isfile() and not Path(x.name).is_absolute() and '..' not in Path(x.name).parts for x in members)
    out.with_suffix('.gz.sha256').write_text(checksum+'  '+out.name+'\n')
    print(json.dumps(dict(path=str(out),bytes=out.stat().st_size,files=len(paths),sha256=checksum)))
if __name__=='__main__':main()
