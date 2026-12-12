"""Lossless optimized PNG copies for API transport; originals never modified."""
import base64,hashlib,io,json
from pathlib import Path
import run_guarded_real_dialogue_review as guarded
import longvision_eval.dialogue_review as review
from longvision_eval.runner import write_json_atomic

original_attachment=review.attachment
def compressed_attachment(root,item):
    from PIL import Image
    part,proof=original_attachment(root,item)
    if proof['source_format'] not in ('MPO','PNG'):
        return part,proof
    source=root/item['path']
    directory=root/'outputs/rd_review/image_transport/png-lossless-v1'
    directory.mkdir(parents=True,exist_ok=True)
    target=directory/(item['sha256']+'.png');record=target.with_suffix('.json')
    with Image.open(source) as im:
        if im.format=='PNG' and ('A' in im.getbands() or 'transparency' in im.info):
            return part,proof
        im.seek(0);rgb=im.convert('RGB');pixels=hashlib.sha256(rgb.tobytes()).hexdigest()
        if not target.exists():
            buffer=io.BytesIO();rgb.save(buffer,format='PNG',optimize=True,compress_level=9)
            temp=target.with_suffix('.png.tmp');temp.write_bytes(buffer.getvalue());temp.replace(target)
        data=target.read_bytes()
        with Image.open(io.BytesIO(data)) as check:
            if check.size!=rgb.size or check.convert('RGB').tobytes()!=rgb.tobytes():
                raise ValueError('Compressed PNG changed pixels')
    old=base64.b64decode(part['image_url']['url'].split(',',1)[1])
    info=dict(source_path=item['path'],source_sha256=item['sha256'],selected_frame=0,
        dimensions=proof['dimensions'],rgb_sha256=pixels,pixel_identical=True,resized_or_cropped=False,
        png_sha256=hashlib.sha256(data).hexdigest(),png_bytes=len(data),old_transport_bytes=len(old),
        transport_copy=target.relative_to(root).as_posix(),used=len(data)<len(old))
    write_json_atomic(record,info)
    proof.update(png_copy=info)
    if len(data)<len(old):
        part=dict(type='image_url',image_url=dict(url='data:image/png;base64,'+base64.b64encode(data).decode()))
        proof['transport_sha256']=info['png_sha256']
    return part,proof

review.attachment=compressed_attachment
if __name__=='__main__':raise SystemExit(guarded.base.main())
