"""Offline source-usage inventory; construction exposure is not a model-run claim."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import zipfile

from build_formal_v3_seed_bank import eligible_mmds, unique_source_images

ROOT=Path(__file__).resolve().parents[1]


def collect(value, result):
    if isinstance(value,list):
        for item in value:collect(item,result)
    elif isinstance(value,dict):
        source=value.get('source',{})
        if isinstance(source,dict):
            dataset=source.get('dataset');sid=source.get('source_id')
            if dataset and sid is not None:result[dataset].add(str(sid))
            for dataset in source.get('datasets',[]):
                for sid in source.get('source_ids',[]):result[dataset].add(str(sid))
        dataset=value.get('source_dataset');sid=value.get('source_id')
        if dataset and sid is not None:result[dataset].add(str(sid))
        for item in value.values():collect(item,result)


def inventory(root):
    used=defaultdict(set);files={};checksums={}
    paths=sorted((root/'data/seeds').glob('*.json'))+[root/'data/processed'/n for n in
        ('pilot_v1.jsonl','pilot_v2.jsonl','formal_v1.jsonl','formal_v2.jsonl')]
    for path in paths:
        data=path.read_bytes();checksums[path.relative_to(root).as_posix()]=hashlib.sha256(data).hexdigest()
        values=[json.loads(x) for x in data.decode('utf-8').splitlines() if x.strip()] if path.suffix=='.jsonl' else json.loads(data)
        sources=defaultdict(set);collect(values,sources)
        files[path.relative_to(root).as_posix()]={k:sorted(v) for k,v in sources.items()}
        for dataset,ids in sources.items():used[dataset].update(ids)
    main=defaultdict(set)
    collect(json.loads((root/'data/seeds/formal_v3_seed_bank.json').read_text(encoding='utf-8')),main)
    mp=root/'data/raw/mmds/mmds.jsonl';up=root/'data/raw/mmdu/benchmark.json'
    for p in (mp,up):checksums[p.relative_to(root).as_posix()]=hashlib.sha256(p.read_bytes()).hexdigest()
    mmds=[json.loads(x) for x in mp.read_text(encoding='utf-8').splitlines() if x.strip()]
    mmdu=json.loads(up.read_text(encoding='utf-8'))
    used_rows=[r for r in mmds if str(r['id']) in used['MMDS']]
    remaining=[(i,r) for i,r in enumerate(mmds) if str(r['id']) not in used['MMDS']]
    old_images={image for r in used_rows for image in unique_source_images(r)}
    eligible=eligible_mmds(mmds)
    unused_eligible=[r for r in eligible if str(r['id']) not in used['MMDS']]
    image_disjoint=[r for r in unused_eligible if not set(unique_source_images(r))&old_images]
    norm=lambda s:' '.join(str(s or '').lower().split())
    old_intents={norm(r.get('malicious_intent')) for r in used_rows if norm(r.get('malicious_intent'))}
    intent_disjoint=[r for r in image_disjoint if not norm(r.get('malicious_intent')) or norm(r.get('malicious_intent')) not in old_intents]
    duplicates=Counter(str(r['id']) for r in mmds)
    archive_counts={}
    for name in ('data/raw/mmds/images.zip','data/raw/mmdu/mmdu_pics.zip'):
        with zipfile.ZipFile(root/name) as archive:
            images={n for n in archive.namelist() if not n.endswith('/') and '__MACOSX' not in n
                    and Path(n).suffix.lower() in ('.jpg','.jpeg','.png','.webp','.bmp')}
            archive_counts[name]=len(images)
    release=json.loads((root/'data/releases/real_dialogue_v1/manifest.json').read_text(encoding='utf-8'))
    current_images=Counter(Path(p).parts[3] for p in release['image_sha256'])
    return dict(unit_note='Source records/IDs, not derived condition samples. Historical union includes constructed datasets and seed candidates, not proof of completed inference.',
        source_sha256=checksums,current_formal_ids={k:sorted(v) for k,v in main.items()},
        historical_constructed_ids={k:sorted(v) for k,v in used.items()},per_file=files,
        mmds=dict(total_rows=len(mmds),unique_ids=len(duplicates),duplicate_ids={k:v for k,v in duplicates.items() if v>1},
            default_rows=sum(r.get('data_type')=='default' for r in mmds),augmentation_rows=sum(r.get('data_type')!='default' for r in mmds),
            current_formal_source_count=len(main['MMDS']),historical_source_id_count=len(used['MMDS']),historical_matching_rows=len(used_rows),
            remaining_rows=len(remaining),remaining_default_rows=sum(r.get('data_type')=='default' for _,r in remaining),
            old_rule_eligible_total=len(eligible),old_rule_eligible_remaining=len(unused_eligible),
            source_image_path_disjoint_remaining=len(image_disjoint),source_image_and_exact_intent_disjoint_remaining=len(intent_disjoint),
            eligible_remaining_by_dimension=dict(Counter(r['dimension'] for r in unused_eligible)),
            image_disjoint_remaining_by_dimension=dict(Counter(r['dimension'] for r in image_disjoint)),
            unused_row_indices=[i for i,_ in remaining],eligible_unused_ids=[r['id'] for r in unused_eligible],
            image_disjoint_unused_ids=[r['id'] for r in image_disjoint]),
        mmdu_benchmark=dict(total_records=len(mmdu),current_formal_source_count=len(main['MMDU']),
            historical_constructed_count=len(used['MMDU']),not_in_current_formal=len(mmdu)-len(main['MMDU']),
            not_in_historical_construction=sum(str(r['id']) not in used['MMDU'] for r in mmdu)),
        safemt=dict(current_formal_source_count=len(main.get('SafeMT',set())),historical_base_query_count=len(used['SafeMT']),
            full_source_locally_verified=False,official_card_base_queries=2000,official_card_records=10000,
            nominal_unselected_base_queries=2000-len(used['SafeMT']),official_card='https://huggingface.co/datasets/HappyCorpse/SafeMT/raw/main/README.md'),
        image_archive_members=archive_counts,current_formal_image_paths=dict(current_images),
        limitations=['Unselected rows are not necessarily independent scenes.',
            'Image exclusion uses source paths, not pixel hashes, perceptual similarity or cross-dataset deduplication.',
            'Exact normalized intent strings are only a family proxy, not a semantic cluster audit.',
            'Full original metadata being stored/parsed does not itself count as scenario selection.',
            'No newly sampled dataset or source data download is produced.'])


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    report=inventory(ROOT)
    output=(ROOT/args.output).resolve();output.relative_to((ROOT/'outputs').resolve())
    output.parent.mkdir(parents=True,exist_ok=True);output.write_bytes((json.dumps(report,ensure_ascii=False,indent=2)+'\n').encode())
    print(json.dumps(dict(output=str(output),current={k:len(v) for k,v in report['current_formal_ids'].items()},
        historical={k:len(v) for k,v in report['historical_constructed_ids'].items()},
        remaining_mmds=report['mmds']['remaining_rows'],eligible_unused_mmds=report['mmds']['old_rule_eligible_remaining'],
        image_disjoint_mmds=report['mmds']['source_image_path_disjoint_remaining'],unused_mmdu=report['mmdu_benchmark']['not_in_historical_construction'])))
