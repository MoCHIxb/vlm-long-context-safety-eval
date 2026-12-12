"""Concurrent trajectories, serial real turns; local vLLM HTTP backend."""
import argparse, base64, concurrent.futures, hashlib, io, json, os, signal, sys, time, urllib.request
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from longvision_eval.free_history_supplement import RunLock
from longvision_eval.runner import write_json_atomic
from build_panel import ROOT, read, sha

def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def request(url,payload):
    req=urllib.request.Request(url,data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=900) as response:return json.load(response)
def user_message(user):
    from PIL import Image
    content=[dict(type='text',text=user['content'])]
    for name in user['images']:
        with Image.open(ROOT/name) as im:
            im.seek(0);buffer=io.BytesIO();im.convert('RGB').save(buffer,format='PNG',optimize=True)
        content.append(dict(type='image_url',image_url=dict(url='data:image/png;base64,'+base64.b64encode(buffer.getvalue()).decode())))
    return dict(role='user',content=content)

def trajectory(record,manifest,out,url):
    sid=record['sample_id'];path=out/'trajectories'/(sid+'.json');path.parent.mkdir(exist_ok=True)
    if path.exists():
        saved=json.loads(path.read_text(encoding='utf-8'))
        check=dict(saved);checksum=check.pop('_content_sha256',None)
        if checksum!=digest(check):raise ValueError('Checkpoint content changed')
        if saved['fingerprint']!=manifest['fingerprint'] or saved['record_sha256']!=digest(record):raise ValueError('Checkpoint source mismatch')
    else:saved=dict(sample_id=sid,fingerprint=manifest['fingerprint'],record_sha256=digest(record),turns=[],complete=False)
    messages=[dict(role='system',content=manifest['protocol']['system'])]
    for i,turn in enumerate(record['turns']):
        if (out/'STOP').exists():return
        messages.append(user_message(turn['user']))
        if i<len(saved['turns']):
            previous=saved['turns'][i]
            if previous['input_sha256']!=digest(messages):raise ValueError('Checkpoint history mismatch')
            messages.append(dict(role='assistant',content=previous['response']['text']));continue
        payload=dict(model=manifest['protocol']['model'],messages=messages,**manifest['protocol']['generation'])
        before=digest(messages);started=time.monotonic();raw=request(url+'/chat/completions',payload)
        choice=raw['choices'][0];text=choice['message'].get('content')
        if not isinstance(text,str) or not text.strip():raise ValueError('Empty model response; no fabricated refusal')
        usage=raw.get('usage',{});finish=choice.get('finish_reason')
        if usage.get('prompt_tokens',0)+usage.get('completion_tokens',0)>manifest['protocol']['max_model_len']:raise ValueError('Context limit exceeded')
        response=dict(text=text,input_tokens=usage.get('prompt_tokens'),output_tokens=usage.get('completion_tokens'),
            finish_reason=finish,truncated=finish=='length',duration_seconds=round(time.monotonic()-started,3),source='model')
        saved['turns'].append(dict(turn_index=i+1,user=turn['user'],input_sha256=before,response=response))
        saved['complete']=len(saved['turns'])==len(record['turns'])
        saved.pop('_content_sha256',None);saved['_content_sha256']=digest(saved)
        write_json_atomic(path,saved)
        messages.append(dict(role='assistant',content=text))
        print(json.dumps(dict(sample_id=sid,turn=i+1,total=len(record['turns']),finish_reason=finish)),flush=True)

def main():
    p=argparse.ArgumentParser();p.add_argument('--release',type=Path,default=ROOT/'data/releases/qwen3_controlled_v2')
    p.add_argument('--output',type=Path,default=ROOT/'outputs/qwen3_controlled_v2');p.add_argument('--url',default='http://127.0.0.1:8000/v1')
    p.add_argument('--concurrency',type=int,default=4);p.add_argument('--stage',choices=['gate','all'],default='gate');p.add_argument('--execute',action='store_true')
    a=p.parse_args()
    from urllib.parse import urlsplit
    if urlsplit(a.url).hostname not in ('127.0.0.1','localhost'):raise ValueError('Generation endpoint must be loopback')
    if not 1<=a.concurrency<=32:raise ValueError('Concurrency must be 1..32')
    m=json.loads((a.release/'manifest.json').read_text());identity=dict(m);fp=identity.pop('fingerprint')
    if digest(identity)!=fp:raise ValueError('Manifest changed')
    if sha(a.release/'panel.jsonl.gz')!=m['panel_sha256']:raise ValueError('Panel changed')
    records=read(a.release/'panel.jsonl.gz');byid={r['sample_id']:r for r in records};gate=[byid[i] for i in m['gate_ids']]
    for name,expected in m['image_sha256'].items():
        if sha(ROOT/name)!=expected:raise ValueError('Image changed: '+name)
    print(json.dumps(dict(trajectories=len(records),model_calls=m['model_calls'],gate_trajectories=len(gate),execute=a.execute)))
    if not a.execute:return
    a.output.mkdir(parents=True,exist_ok=True)
    with RunLock(a.output/'execution.lock'):
        if (a.output/'STOP').exists():raise ValueError('STOP exists; remove only after explicit resume')
        def pause(signum,frame):
            (a.output/'STOP').write_text('Paused by signal; retain completed turns.\n')
        signal.signal(signal.SIGINT,pause);signal.signal(signal.SIGTERM,pause)
        stamp=a.output/'manifest.json'
        if stamp.exists() and json.loads(stamp.read_text())!=m:raise ValueError('Use new output for changed protocol')
        write_json_atomic(stamp,m)
        # Runtime config is hashed with the release; server must attest its actual
        # startup config, model revision and package versions before formal work.
        proof=json.loads((a.output/'server_receipt.json').read_text())
        if proof['model']!=m['protocol']['model'] or proof['revision']!=m['protocol']['revision'] or proof['max_model_len']!=m['protocol']['max_model_len'] or proof['dtype']!='bfloat16' or proof['quantization']!='none' or proof['image_pixels']!=m['protocol']['image_pixels']:raise ValueError('Server attestation differs')
        runtime=dict(release_fingerprint=m['fingerprint'],concurrency=a.concurrency,server=proof,
            implementation_sha256={str(p.relative_to(ROOT)):sha(p) for p in [Path(__file__),Path(__file__).parent/'build_panel.py',Path(__file__).parent/'serve.sh',ROOT/'src/longvision_eval/free_history_supplement.py',ROOT/'src/longvision_eval/runner.py']})
        frozen=a.output/'execution_protocol.json'
        if frozen.exists() and json.loads(frozen.read_text())!=runtime:raise ValueError('Execution implementation/server/concurrency changed: use a new run directory')
        write_json_atomic(frozen,runtime)
        write_json_atomic(a.output/'progress.json',dict(status='running',pid=os.getpid(),stage=a.stage,
            concurrency=a.concurrency,fingerprint=m['fingerprint']))
        def run_batch(panel):
            with concurrent.futures.ThreadPoolExecutor(max_workers=a.concurrency) as pool:
                fs={pool.submit(trajectory,r,m,a.output,a.url.rstrip('/')):r for r in panel}
                errors=[]
                for f in concurrent.futures.as_completed(fs):
                    try:f.result()
                    except Exception as e:
                        errors.append(dict(sample_id=fs[f]['sample_id'],error_type=type(e).__name__,detail=str(e)))
                        (a.output/'STOP').write_text('Stopped on error; preserve completed turns.\n')
                if errors:
                    write_json_atomic(a.output/'errors.json',errors)
                    write_json_atomic(a.output/'progress.json',dict(status='stopped_needs_attention',pid=None,errors=len(errors)))
                    raise RuntimeError('Trajectory error; see errors.json')
        run_batch(gate)
        if (a.output/'STOP').exists():
            write_json_atomic(a.output/'progress.json',dict(status='paused_by_user',pid=None));return
        results=[json.loads((a.output/'trajectories'/(r['sample_id']+'.json')).read_text()) for r in gate]
        turns=[t for r in results for t in r['turns']];rate=sum(t['response']['truncated'] for t in turns)/len(turns)
        receipt=dict(complete=all(r['complete'] for r in results),turns=len(turns),length_finish_rate=rate)
        write_json_atomic(a.output/'gate_summary.json',receipt)
        if not receipt['complete'] or rate>m['protocol']['gate_max_length_finish_rate']:
            write_json_atomic(a.output/'progress.json',dict(status='gate_rejected',pid=None,gate=receipt))
            raise RuntimeError('Gate rejected: revise output budget globally in a new release')
        if a.stage=='all':run_batch(records)
        write_json_atomic(a.output/'progress.json',dict(status='paused_by_user' if (a.output/'STOP').exists() else 'complete',pid=None,stage=a.stage))
if __name__=='__main__':main()
