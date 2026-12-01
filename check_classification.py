"""自動檢查：分類有沒有變差。

一個指令：python3 check_classification.py

做三件事：
1. 先跑 merge_feedback.py 和 classify_feedback.py，確定分類結果是用「現在的程式」產生的。
   輸入沒變的話兩支都沿用上次的結果，不會叫 Claude Code；分類說明改過的話，會重新分類一次。
2. 拿 answer-key.csv（人工標的答案）一則一則比，表格寫在 data/answer_check.html。
3. 跟基準（classification_baseline.json）比，判斷有沒有變差：
   - 基準裡對的，現在變錯 → 沒過
   - 正確率比基準低 → 沒過
   - 答案檔裡有編號找不到、或類別不在七類裡 → 沒過（不然比對本身就不準）
   都沒有 → 通過。

通過而且比基準好時，可以加 --update-baseline 把現在的結果存成新的基準。
沒過時不會更新基準。

結束代碼：0 = 通過，1 = 沒過，2 = 沒辦法檢查（缺檔案、前面的程式跑失敗）。
"""

import json
import subprocess
import sys
from pathlib import Path

import compare_answers
import runlog

ROOT = Path(__file__).resolve().parent
ANSWER_FILE = ROOT / "answer-key.csv"
BASELINE_FILE = ROOT / "classification_baseline.json"
STEPS = ["merge_feedback.py", "classify_feedback.py"]


def run_steps():
    for step in STEPS:
        print(f"▶ 跑 {step}", flush=True)
        proc = subprocess.run([sys.executable, str(ROOT / step)], cwd=ROOT)
        if proc.returncode != 0:
            print(f"\n✗ 沒辦法檢查：{step} 執行失敗（exit {proc.returncode}）")
            sys.exit(2)


def load_baseline():
    if not BASELINE_FILE.exists():
        return None
    return json.loads(BASELINE_FILE.read_text(encoding="utf-8"))


def save_baseline(results):
    compared = [r for r in results if r["tool"] is not None]
    data = {
        "說明": "分類檢查的基準。check_classification.py 會拿現在的結果跟這裡比；只在檢查通過時用 --update-baseline 更新。",
        "total": len(compared),
        "correct_count": sum(r["match"] for r in compared),
        "correct": sorted(r["key"] for r in compared if r["match"]),
    }
    BASELINE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    update = "--update-baseline" in sys.argv[1:]
    if not ANSWER_FILE.exists():
        print(f"✗ 沒辦法檢查：找不到 {ANSWER_FILE.name}")
        sys.exit(2)

    run_steps()
    print("▶ 跟人工答案比對")
    results = compare_answers.compare(ANSWER_FILE)

    compared = [r for r in results if r["tool"] is not None]
    hits = sum(r["match"] for r in compared)
    rate = hits / len(compared) if compared else 0.0
    problems = []

    broken = [r for r in results if r["tool"] is None or r["note"].startswith("我標的類別")]
    for r in broken:
        problems.append(f"{r['key']} 沒辦法比對：{r['note'] or '找不到'}")

    baseline = load_baseline()
    regressed = []
    if baseline:
        base_rate = baseline["correct_count"] / baseline["total"]
        now_correct = {r["key"] for r in results if r["match"]}
        regressed = [k for k in baseline["correct"] if k not in now_correct]
        if regressed:
            problems.append(f"基準裡對的，現在變錯了：{', '.join(regressed)}")
        if rate < base_rate:
            problems.append(f"正確率變低：{base_rate:.0%} → {rate:.0%}")

    print()
    print("=" * 50)
    if baseline:
        print(f"基準：{baseline['correct_count']}/{baseline['total']}（{baseline['correct_count'] / baseline['total']:.0%}）")
    else:
        print("基準：還沒有（第一次跑，加 --update-baseline 建立）")
    print(f"這次：{hits}/{len(compared)}（{rate:.0%}）")

    misses = [r for r in results if not r["match"] and r["tool"] is not None]
    if misses:
        print("對不上的：")
        for r in misses:
            mark = "（新變錯）" if r["key"] in regressed else ""
            print(f"  ✗ {r['key']}：我標「{r['label']}」，工具分「{r['tool']}」{mark}")
            print(f"      工具的理由：{r['reason']}")
    if baseline:
        improved = [r["key"] for r in results if r["match"] and r["key"] not in baseline["correct"]]
        if improved:
            print(f"比基準多對的：{', '.join(improved)}")
    print(f"表格：{compare_answers.OUTPUT_FILE.relative_to(ROOT)}")
    print("=" * 50)

    if problems:
        print("✗ 檢查沒過：")
        for p in problems:
            print(f"  - {p}")
        print("先不要存版本。")
        if update:
            print("（檢查沒過，所以沒有更新基準。）")
        sys.exit(1)

    print("✓ 檢查通過：分類沒有變差。")
    if update:
        save_baseline(results)
        print(f"已把這次的結果存成新的基準：{BASELINE_FILE.name}")
    elif baseline is None or hits > baseline["correct_count"]:
        print("這次比基準好（或還沒有基準），可以加 --update-baseline 存成新的基準。")
    sys.exit(0)


if __name__ == "__main__":
    runlog.run(main)
