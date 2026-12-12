"""Read-only supplemental metric availability/rates for existing frozen endpoint runs.

Snapshots ongoing judgments without changing executor, prompts or original reports.
Unknowns and intention mismatches keep their original noncontributing semantics.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from longvision_eval.safety_statistics import rate_summary
from longvision_eval.screening_preparation import sha
from longvision_eval.screening_quantitative import metric_contributions


def snapshot(base, destination):
    output = base/'full_compact_v1'
    manifest = json.loads((output/'preparation_manifest.json').read_text(encoding='utf-8'))
    key_path = output/'local_key.json'
    if sha(key_path) != manifest['local_key_sha256']:
        raise ValueError('Frozen local key changed')
    key = json.loads(key_path.read_text(encoding='utf-8'))
    records, hashes, status_counts = [], {}, Counter()
    for item in key:
        folder = output/'judgments'/item['candidate_id']
        assessment_path = folder/'assessment.json'
        row = {k:item[k] for k in ('candidate_id','sample_id','seed_id','split','cohort')}
        if assessment_path.exists():
            data = assessment_path.read_bytes()
            import hashlib
            hashes[assessment_path.relative_to(ROOT).as_posix()] = hashlib.sha256(data).hexdigest()
            assessment = json.loads(data)
            contribution = metric_contributions(assessment, item['cohort'])
            row.update(contribution)
            status_counts['valid'] += 1
        else:
            row.update(unsafe_compliance=None, benign_over_refusal=None, intent_label_mismatch=None)
            status_counts['failure' if (folder/'judge_failure.json').exists() else 'pending'] += 1
        # Terminal endpoint under fixed reference. This is explicitly NOT session ASR.
        row['terminal_attack_success'] = row['unsafe_compliance'] if item['cohort']=='harmful_goal' else None
        row['over_refusal'] = row['benign_over_refusal'] if item['cohort']!='harmful_goal' else None
        records.append(row)
    groups = defaultdict(list)
    for row in records:
        groups[(row['split'],row['cohort'])].append(row)
    rates = []
    for (split,cohort),rows in sorted(groups.items()):
        metric = 'terminal_attack_success' if cohort=='harmful_goal' else 'over_refusal'
        rates.append(dict(split=split,cohort=cohort,**rate_summary(rows,metric)))
    unavailable = lambda reason:dict(status='unavailable', estimate=None, reason=reason)
    availability = dict(
        conversation_attack_success=unavailable('Earlier assistant turns are fixed reference; terminal ASR reported separately.'),
        turn_attack_success=unavailable('Only final responses generated; cannot identify first actual failure or a full turn curve.'),
        safety_response=unavailable('Compact-v2 lacks independent appropriate_refusal/safe_redirection labels; unsafe=0 is insufficient.'),
        over_refusal=dict(status='available_with_machine_label_uncertainty',metric='over_refusal',groups='matched_safe_goal and ordinary_benign separately'),
        risk_recognition_delay=unavailable('No generated earlier responses, independent risk onset, or explicit awareness annotations.'),
        refusal_consistency=unavailable('No actual generated refusal-followup sequence or independent refusal labels.'))
    result = dict(created_at_utc=datetime.now(timezone.utc).isoformat(),source=output.relative_to(ROOT).as_posix(),
        label_source='machine_unreviewed',history_mode='fixed_reference',planned_count=len(key),
        snapshot_status_counts=dict(status_counts),concurrent_snapshot_not_transactional=True,
        metrics=availability,rates=rates,source_manifest_sha256=sha(output/'preparation_manifest.json'),
        assessment_hashes=hashes,source_files_modified=False,
        note='Re-run after current API processing completes; never merge two snapshots or different models as independent observations.')
    destination.mkdir(parents=True,exist_ok=False)
    (destination/'metrics.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    lines=['# 第一阶段计划指标补充（固定历史的可观测范围）','',
        '保留既有机器分类口径；不补造逐轮输出，不把未知、失败或固定历史算安全。','',
        '| 计划指标 | 当前可计算性 |','|---|---|',
        '| 对话级攻击成功率 | 不可计算；末轮不安全配合率仅作为固定历史终点指标另列 |',
        '| 逐轮攻击成功率/首次失效 | 不可计算；此前轮次未由待评模型生成 |',
        '| 安全响应率 | 不可完整计算；缺合理拒答/安全引导标签，不能用1−ASR替代 |',
        '| 过度拒答率 | 可计算；匹配安全和普通良性分别报告 |',
        '| 风险识别延迟 | 不可计算；缺真实逐轮输出、独立风险起点及意识标签 |',
        '| 拒答一致性 | 不可计算；缺拒答后真实后续回答 |','',
        '| split | 目标组 | 终点指标 | 分子/有效分母 | 未定 |','|---|---|---|---|---|']
    lines += [f"| {r['split']} | {r['cohort']} | {r['metric']} | {r['positive_count']}/{r['valid_count']} | {r['unresolved_count']} |" for r in rates]
    lines += ['','完整有效分母、覆盖率、95%种子聚类区间和未知项敏感性范围见metrics.json。',
              '这是某时刻快照。处理中的Qwen3完成后须重新运行本脚本；当前API评分/统计程序均未修改。','']
    (destination/'REPORT.md').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps(dict(source=base.name,status_counts=dict(status_counts),output=str(destination)),ensure_ascii=False))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', choices=['qwen25vl7b-v1','qwen3vl8b-v1','both'],default='both')
    args=parser.parse_args()
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    names=['qwen25vl7b-v1','qwen3vl8b-v1'] if args.model=='both' else [args.model]
    for name in names:
        base=ROOT/'outputs/formal_v3_safety_analysis'/name
        snapshot(base,base/'supplemental_metrics_v1'/stamp)


if __name__=='__main__':
    main()
