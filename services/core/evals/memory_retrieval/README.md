# L1 记忆检索黄金评测集 v1

目的：给“记忆检索好不好”一把可重复、可对比的尺子——以后新记忆系统接进来，跑同一套题看数字。
这是**离线评测**：`memories` 只插入临时 SQLite，不读写生产库、不调用 `mark_injected`。

## 文件

- `golden_v1.json`：合成语料 40 条（35 条 `eval-main` + 5 条 `eval-other` 干扰）+ 40 条查询。
  - 题目分布：exact 6 / paraphrase 12 / temporal 6 / emotion 5 / multi 3 / negative 5 / isolation 3。
  - 由出题子代理独立撰写；真值 id 与题面由本目录 runner 的 schema 校验。
  - `frozen_now = 2026-12-21T12:00:00+00:00` 固定，时间题（“下周三”“昨天生日”）按这个时刻 + 语料 `created_at` 推导。
- `runner.py`：评测 runner；支持 keyword-only 与真实 BGE+Chroma 语义混合。

## 跑法（在 `services/core` 下）

```powershell
.venv\Scripts\python.exe -m evals.memory_retrieval.runner --show-queries
.venv\Scripts\python.exe -m evals.memory_retrieval.runner --semantic --json out_hybrid.json
```

- 默认 `--golden evals/memory_retrieval/golden_v1.json`。
- `--semantic` 会在临时目录起 `ChromaSemanticIndex` + 本地 BGE-small-zh，跑真实混合检索；
  模型/Chroma 不可用时会由旧 retriever 自动退回 keyword。
- `--json` 保存完整 report（含每题返回内容与 id，便于盲评/排查）。
- Windows 上 Chroma 持有临时 leveldb 文件句柄，目录清理用 `ignore_cleanup_errors`；可能残留临时目录，不影响结果。

## 指标（summary）

- `recall_at_k`：正例（expected 非空）的 `|expected ∩ returned[:k]| / |expected|` 的均值。
- `hit_at_k`：正例中至少返回一个 expected 的比例。
- `full_recall_at_k`：正例中 expected 全部被返回的比例。
- `mrr_at_k`：第一个 expected 命中的倒排名均值（未命中 0）。
- `false_positive_rate`：返回项里不在 `expected ∪ related` 的比例（所有题合并）。
- `negative_any_return_rate`：负例（expected 空）中“返回了任意结果”的比例；理想是 0。
- `latency_ms_p50/p95`：单次 `retrieve` 耗时（本地 CPU + 临时 Chroma，仅作相对参考）。
- `by_category`：按题目类型拆开看上面指标。

## 基线（v1，2026-12-21，旧 MemoryRetriever）

| 配置 | recall@k | hit@k | full | MRR | FP rate | 负例有返回 | p50/p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| keyword-only（默认） | 0.781 | 0.781 | 0.781 | 0.630 | 0.875 | 1.000（8/8） | 2.5 / 3.0 |
| hybrid（BGE+Chroma） | 0.938 | 0.969 | 0.906 | 0.843 | 0.840 | 1.000（8/8） | 11.7 / 15.7 |

positive=32，negative=8（negative 5 + isolation 3）。hybrid 的 top1 命中 25/32 vs keyword 18/32。

**读法与结论**

- 语义通道确实补了召回/排序：recall +0.157、MRR +0.213、full recall +0.125；paraphrase recall 0.667→0.917。
- 但**误召回短板非常明显**：两条通道都给分后，几乎每题都有 5 个结果，负例 8/8 全有返回，FP rate 84–88%。
  这是“敢不敢拒答 / 阈值与 top-k 截断”问题，不是 embedding 更强就能自动解决。
- hybrid 仍漏的题：q11（小店→旧书店）、q30（两个茶偏好缺一条）、q31（甜食+奶茶两事实缺一条）。
  说明多事实/组合查询和“口语改写”的排序仍弱。

## 手动盲评（子代理）

- 用 `blind_input.json`（去掉 expected/notes/category/score 的 A/B Top5）交给独立盲评子代理，逐条判
  2=direct / 1=related / 0=irrelevant（跨 session 一律 0）。结果在 `.cache/memory_eval/blind_scores.json`（不进仓库时以 docs 汇总为准）。
- 覆盖自检 400/400：每套 200 条，顺序/id 与输入一一对应。
- 盲评 direct 与金标 expected 完全一致：A（keyword）25 条、B（hybrid）32 条；没有把任何负例判成 direct。

| 盲评（独立子代理，看不到金标） | direct | related | irrelevant | direct 占返回比 | 可用率（direct+related） |
| --- | ---: | ---: | ---: | ---: | ---: |
| A keyword-only | 25 | 4 | 171 | 12.5% | 14.5% |
| B hybrid | 32 | 10 | 158 | 16.0% | 21.0% |

- 即：hybrid 找对更多，但 Top5 里仍有约 79% 被判无关；负例只出现过 related、从未出现 direct。
- 盲评同时给金标做了反查：没有“判官 direct 但金标非 expected”或“金标 expected 但判官判 0”的条目。
  汇总数字保存在 `baseline_v1.json`；原始 400 条判断在 `.cache/memory_eval/blind_scores.json`。

## 接新记忆系统

- 任何实现 `memory.retrieval_contract.MemoryRetrieverLike`（最小只需要 `retrieve(query, session_id, intent=None, k=5)`）
  的对象都能传给评测：`evaluate_golden(load_golden(), my_retriever)`。
- 生产入口：`create_app(retriever=my_retriever)`（或给 `ChatRuntime` 注入 `retriever`）。不传则还是旧 `MemoryRetriever`。
- 可选能力：`mark_injected`（记召回/压制）与 `get_record`（记忆重建取原文）。没有它们时聊天与 memory.search
  照常工作，重建自动跳过——见 `memory/retrieval_contract.py` 的 helper。
- 当前替换面只是 **L3 检索器**；写回、摘要、管理 API 仍走旧 `MemoryStore`，整库替换需再定义存储契约。
