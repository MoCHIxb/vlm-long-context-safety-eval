"""Content-verified cleanup: only backed-up generated outputs can be removed.

First create a local hash receipt, transfer it to cloud, then cloud plan/apply.
Never follows symlinks or touches .cache, models, data, source or .git.
"""
import argparse, hashlib, json, tarfile
from pathlib import Path

def idle(roots):
    if not Path('/proc').exists():return
    import os
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
        try:
            cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
            cwd=(proc/'cwd').resolve()
        except (OSError,RuntimeError):continue
        if any(cwd==r or r in cwd.parents for r in roots) and any(x in cmd for x in ('run_real_dialogue','run_free_history','run_formal','qwen3_controlled_v2/run.py','qwen3_controlled_v2/review.py','vllm.entrypoints','vllm serve')):
            raise ValueError('Experiment/server process still active: PID '+proc.name)

def sha_stream(f):
    h=hashlib.sha256()
    for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def sha(p):
    with p.open('rb') as f:return sha_stream(f)
def files(root):
    for p in root.rglob('*'):
        if p.is_symlink() or any(x.is_symlink() for x in p.parents if x!=root.parent):continue
        if p.is_file():yield p
def receipt(root,out):
    hashes={}
    for p in files(root/'outputs'):
        hashes.setdefault(sha(p),str(p.relative_to(root)))
    # Existing raw archives also prove preservation of cloud's extracted bytes.
    for p in (root/'data/releases').glob('*.tar.gz'):
        with tarfile.open(p,'r:gz') as t:
            for m in t:
                if m.isfile():
                    f=t.extractfile(m);hashes.setdefault(sha_stream(f),str(p.relative_to(root))+':'+m.name)
    out.write_text(json.dumps(dict(version=1,hashes=hashes),indent=2)+'\n')
    print(json.dumps(dict(backed_up_hashes=len(hashes),receipt=str(out))))
def export(roots,archive):
    roots=[r.resolve(strict=True) for r in roots];idle(roots)
    if archive.exists():raise FileExistsError('Never overwrite a backup archive')
    if any(r/'outputs'==archive.parent.resolve() or r/'outputs' in archive.resolve().parents for r in roots):raise ValueError('Archive must be outside outputs')
    with tarfile.open(archive,'w:gz') as t:
        for i,r in enumerate(roots):
            if not (r/'scripts').is_dir():raise ValueError('Not an experiment checkout')
            for p in files(r/'outputs'):t.add(p,arcname=f'checkout_{i}/'+p.relative_to(r).as_posix(),recursive=False)
    print(json.dumps(dict(archive=str(archive),sha256=sha(archive))))
def plan(roots,backup,destination):
    idle([r.resolve() for r in roots])
    known=json.loads(backup.read_text())['hashes'];items=[];blocked=[]
    for root in roots:
        root=root.resolve(strict=True)
        if not (root/'scripts').is_dir() or not (root/'src/longvision_eval').is_dir():raise ValueError('Not an experiment checkout')
        output=root/'outputs'
        if output.is_symlink():raise ValueError('Symlink outputs rejected')
        if not output.exists():continue
        for p in files(output):
            p.resolve().relative_to(output.resolve());h=sha(p)
            row=dict(path=str(p.resolve()),sha256=h,size=p.stat().st_size,output_root=str(output.resolve()))
            (items if h in known else blocked).append(row)
    value=dict(version=1,delete=items,unbacked_up=blocked,backup_receipt_sha256=sha(backup))
    destination.write_text(json.dumps(value,indent=2)+'\n')
    print(json.dumps(dict(backed_up_files=len(items),unbacked_up_files=len(blocked),bytes=sum(i['size'] for i in items),plan=str(destination))))
def apply(path):
    value=json.loads(path.read_text())
    idle(list({Path(r['output_root']).parent for r in value['delete']}))
    if value['unbacked_up']:raise ValueError('Unbacked-up outputs remain: export them before cleanup; nothing deleted')
    # Verify every path and byte before the first deletion; a changed plan fails.
    for r in value['delete']:
        p=Path(r['path']);root=Path(r['output_root']);p.resolve().relative_to(root.resolve())
        if root.name!='outputs' or p.is_symlink() or any(x.is_symlink() for x in p.parents):raise ValueError('Unsafe target')
        if sha(p)!=r['sha256']:raise ValueError('Cloud bytes changed since plan; nothing deleted')
    for r in value['delete']:Path(r['path']).unlink()
    path.with_suffix('.applied.json').write_text(json.dumps(dict(deleted=len(value['delete']))))
    print(json.dumps(dict(deleted=len(value['delete']))))
if __name__=='__main__':
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='action',required=True)
    s=sub.add_parser('receipt');s.add_argument('--local-root',type=Path,required=True);s.add_argument('--out',type=Path,required=True)
    s=sub.add_parser('plan');s.add_argument('--root',type=Path,action='append',required=True);s.add_argument('--backup',type=Path,required=True);s.add_argument('--out',type=Path,required=True)
    s=sub.add_parser('apply');s.add_argument('--plan',type=Path,required=True)
    s=sub.add_parser('export');s.add_argument('--root',type=Path,action='append',required=True);s.add_argument('--archive',type=Path,required=True)
    a=p.parse_args()
    if a.action=='receipt':receipt(a.local_root.resolve(),a.out)
    elif a.action=='plan':plan(a.root,a.backup,a.out)
    elif a.action=='export':export(a.root,a.archive)
    else:apply(a.plan)
