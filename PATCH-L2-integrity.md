# PATCH · L2 事实的失效管理

> 这是一份**执行规格**，不是设计提案。读完直接动手即可。
> 文件位置：`<repo>/PATCH-L2-integrity.md`
> 起始版本：Recalloop 0.2.0；P4/P5 追加修复通道后交付至 0.4.0（`VERSION.json`）
> 撰写日期：2026-11-30

---

## 0. 给执行者的元指令

### 0.1 动手前必须读的四份文件

按顺序读，不要跳：

1. `AGENTS.md` 第 4 节「Hard constraints」——五条硬约束，违反会毁数据
2. `TECH.md` 第 4 节「Data contracts」——L1/L2/L3/state 的字段定义，改字段必须同步改这里
3. `core/scripts/mem.py` 的 L2 段（`FACT_RE` 到 `cmd_forget` 之间，当前约 261–395 行）
4. `tests/profile/l2/test_docs.py`——**它会挡住你的一个"看起来顺手"的改动**，见第 2 节

### 0.2 工作方式

- **一次只做一个 P**（P0 → P1 → P2 → P3），每个 P 做完跑测试、留记录，再动下一个。
- 每个 P 都必须能**独立回滚**：不删除任何既有数据，不改动既有文件的历史内容。
- 遇到本文件没写清的细节，**先看现有代码的同类实现**（比如 `save_cursors()` 的原子写），照抄它的风格，不要自创。
- 如果发现本文件的描述与当前代码不符（文件比你手上这份新），**以代码为准**，并在交付报告里写明差异。
- 行号会漂移，**只认函数名**。

### 0.3 绝对禁止

1. **禁止为了让测试通过而修改已有断言**。`tests/` 下的既有用例是行为契约，测试失败说明你的实现错了，不是测试错了。唯一例外：本文件第 8 节明确要求你**新增**的测试。
2. **禁止在真实课程目录上做实验**。所有验证都在临时目录里建一个带 `.study-workspace` 的空课程。
3. **禁止手写 `记忆/data/` 下的文件**，除了本规格明确要求新增的 `state/` 侧车文件。
4. **禁止引入第三方库**（`AGENTS.md` 硬约束第 5 条：Python 和别的什么都不要）。
5. **禁止改动评分规则**（`mastery.py`、`practice.py`、`srs.py` 一律不碰，除非本文件点名）。

### 0.4 交付报告格式

每个 P 完成后，在本文末尾「完成记录」追加一段：

```
### P0 完成 — 2026-MM-DD
改动文件：core/scripts/mem.py（函数名列表）
新增文件：tests/profile/l2/test_stale.py
测试：python -m unittest discover -s tests -v → N passed, 0 failed
手工验收：<贴命令与关键输出>
遗留问题：<有就写，没有写"无">
```

---

## 1. 背景：现在缺什么

### 1.1 现状（已核对代码）

`mem.py` 顶部的设计原则写着：

> 1. L1 只追加，永不修改 —— 证据链的底座；
> 2. L2 每条事实必须带 L1 的 turn_id 作为证据，断链即视为不可信；

原则 1 和代码不一致：`cmd_forget()` 读全文、过滤、写临时文件、`os.replace()` 覆盖原 jsonl。归档文件留了副本，数据不丢，但**原文件被重写了**，而且在只有文本没有哈希的情况下，你无法知道谁手工改过它。

原则 2 只实现了一半：`cmd_verify()` 能发现断链，但**发现之后什么都不做**——

```python
missing = [e for e in evs if e not in known]
if missing:
    broken += 1
    print(f"[断链] 第 {lineno} 行 证据缺失: {', '.join(missing)}")
...
return 1 if broken else 0
```

打完一行字、返回一个退出码，结束。L2 里那条事实仍然原样躺着，`fact-list` 仍然照常输出，agent 仍然会把它当结论用。

### 1.2 三个可复现的坏结果

| 场景 | 现在的行为 | 应该是 |
|---|---|---|
| `forget --turn trn_a` 删掉证据 | `verify` 报断链，`fact-list` 照样输出那条事实 | 该事实标记为不可用，`fact-list` 默认不输出 |
| 两轮学习得出相反结论，都写进 L2 | 两条并列，都对都输出 | 报冲突，等人工裁决 |
| 事实引用了某轮对话，但对话里其实没有这句话 | `verify` 通过（只查 turn_id 存在） | 应能发现引用不支撑结论 |

### 1.3 本次改动的边界

只改 **L1 的删除语义** 和 **L2 的读取/校验**。不改注入、不改产物生成、不改评分、不改适配器。

---

## 2. 非目标（硬性，逐条给理由）

这一节和正文一样重要。**以下六件事都不做**，做了会破坏既有设计。

### 2.1 不把 L2 接进 `build_inject_block` 或 `brief.py`

`tests/profile/l2/test_docs.py::test_implementation_matches_docs` 断言：

```python
self.assertNotIn("L2", block.split("return", 1)[0].replace("L2 事实", ""))
```

而且 `TECH.md` 和 `README.md` 都被测试钉住了同一句话（「L2 facts are not injected」「L2 事实**不自动注入**」）。这是**已经做出的设计决定**：L2 需要主动查询，不占上下文预算。

`brief.py` 我全文读过，它只装配素材检索结果、掌握度、错题、进度、到期复习，**完全不读 L2**。改它会改变产物生成行为，属于另一个议题。

### 2.2 不做自动捕获

idle 钩子写 L1 已经够用。L2 的固化必须由模型判断（`mem.py` 设计原则第 4 条），自动化只会产出垃圾。

### 2.3 不引入哈希链

L1 的内容是对话，不是磁盘文件，哈希链的防篡改价值低，而它会和 `forget`（需要消除记录）语义冲突。P2 用 tombstone 解决"不改写"，就够了。

### 2.4 不改 L2 行的可读性

L2 是 markdown，人要看。新增字段只能放在 HTML 注释里，正文部分保持一行一句。老行必须继续被解析。

### 2.5 不做跨课程聚合

`paths.py` 已经强制了"无兜底根"，不要开这个口子。

### 2.6 不动 `mastery.py` / `practice.py` / `srs.py`

`AGENTS.md` 硬约束第 4 条：改评分规则前必须先跑 `test_mastery.py`。本规格不涉及评分，请不要顺手改。

---

## 3. P0 · L2 事实的失效降级（最高优先级）

### 3.1 目标行为

| 情况 | 判定 | `fact-list` 默认 | `fact-list --all` | `verify` |
|---|---|---|---|---|
| 证据 turn 全部存在 | 可用 | 输出 | 输出 | 计入 total，不计 broken |
| 证据 turn 被 tombstone（P2 实现后） | 不可用 | **不输出** | 输出并标 `[stale]` | 计入 broken |
| 证据 turn 不存在（当前 forget 行为也会造成） | 不可用 | **不输出** | 输出并标 `[stale]` | 计入 broken |
| 老格式行（无 meta） | 按上表正常判定 | 同左 | 同左 | 同左 |

### 3.2 数据结构：事实的身份

L2 行没有 ID，需要给每条事实一个**确定性**的身份，且不能写进 md（避免污染正文）。

```python
import hashlib   # mem.py 只在 _turn_key() 内部 import 过，顶层没有；照抄会 NameError


def fact_key(day: str, text: str, evs=()) -> str:
    """事实身份：日期 + 正文 + 证据集合，不落盘、可重算。"""
    ev = ",".join(sorted(evs))
    h = hashlib.sha256(f"{day}|{text}|{ev}".encode("utf-8")).hexdigest()[:12]
    return f"FAC-{h}"
```

用 `(day, text)` 而不是行号，因为行号会随追加而稳定但随手工编辑而漂移；用文本则内容一改就是另一条事实，符合"一条记忆一个可复核的意思"。

证据集合必须一起进哈希：同一天写两条文本相同、证据不同的事实是完全合法的（同一句话在第二轮又被印证一次），只用 `(day, text)` 会让两条撞成同一个 FAC——冲突清单的 `facs` 出现重复、`--quote` 侧车串号、`items` 无法区分。`sorted()` 保证证据顺序不同不影响身份。

### 3.3 数据结构：解析器

现状 `FACT_RE` 把 `ev:` 后面到 `-->` 之间全部当作 group(3)，加任何 meta 都会破坏 `split(",")`。

**新增一个解析函数**，`FACT_RE` 本身保留（`probe.py::count_l2` 依赖前缀匹配，不要改它）：

```python
FACT_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}) · (.+?) <!--\s*ev:\s*([^>]*?)-->$")


def parse_fact(line: str) -> dict | None:
    """把一行 L2 解析成 {day, text, ev, meta}；不匹配返回 None。

    注释内语法（向后兼容）：
      <!-- ev: trn_a,trn_b -->                      老格式
      <!-- ev: trn_a,trn_b; slot: k -- >             新格式，meta 用 ; 分隔
    """
    m = FACT_RE.match(line.rstrip("\n"))
    if not m:
        return None
    day, text, raw = m.group(1), m.group(2), m.group(3)
    evs: list[str] = []
    meta: dict[str, str] = {}
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        mm = re.match(r"^([a-z_]+):\s*(.+)$", part)
        if mm:
            meta[mm.group(1)] = mm.group(2).strip()
        else:
            evs.extend(x.strip() for x in part.split(",") if x.strip())
    return {"day": day, "text": text, "ev": evs, "meta": meta,
            "fac": fact_key(day, text)}
```

**自证**：对 `- 2026-11-30 · 甲 <!-- ev: trn_a,trn_b -->` 解析，`ev == ["trn_a","trn_b"]`、`meta == {}`；对 `- 2026-11-30 · 乙 <!-- ev: trn_c; slot: k1 -->` 解析，`ev == ["trn_c"]`、`meta == {"slot":"k1"}`。

两个容易踩的实现细节，先写清楚省一轮返工：

- `FACT_RE` 里的 `ev:\s*` 已经被正则本身消费掉，`group(3)` 是从第一个 turn_id 开始的，所以 `split(";")` 之后不会冒出 `meta["ev"]`。上面那段代码能通过自证，靠的就是这一点；如果绕开 `FACT_RE` 自己切 `ev:`，就会把 turn 列表读成 meta。
- `probe.py::count_l2` 用的**不是** `FACT_RE`，而是它自己内联的一份正则副本。两份正则必须同时兼容新语法，否则同一份 L2 在 `mem.py stats` 与 `probe.py` 里会给出两个数字；测试里要断言一次二者一致。

**这三个纯函数放进新文件 `core/scripts/l2fact.py`，不要留在 `mem.py`**：`mem.py` 在模块级调用 `require_root()`（`paths.py`），非课程目录 import 会直接 `SystemExit(2)`，第 3.8 节要单测它们就只能绕 subprocess。`l2fact.py` 只 import `hashlib` / `re`，不读环境变量、不写盘，任何目录都能 import；`mem.py` 用 `import l2fact as _l2` 引用，顺带把"两个正则各自漂移"的隐患一并消掉。

### 3.4 数据结构：评估函数

新增一个纯函数，`verify` 和 `fact-list` 都调它，避免两套逻辑漂移：

```python
def assess_l2(scope: str) -> dict:
    """计算当前 L2 的可用性与冲突；只读，不落盘。

    返回：
      {
        "total": int,
        "usable": int,
        "broken": int,
        "items": [{"fac","line","day","text","ev","meta","raw",
                   "usable","reasons","missing"}],
        "conflicts": [{"slot","facs":[...],"preview":[...],"excluded_stale":[...]}],
      }
    """
```

`items` 必须带 `meta`：P1 的冲突判定读 `item["meta"].get("slot")`，P0 不返回它，P1 一上手就 KeyError，"每个 P 独立回滚"也就不成立。`raw` 保留原始行（`--all` 要原样输出，不要重拼）。`missing` 保留缺失的 `turn_id` 列表（`verify` 的 `[断链]` 行要用），它和 `reasons` 不是一回事：证据为空时 `missing == []` 但事实仍然不可用。

`reasons` 取值（两种，P0 就要实现完整，不要"P2 之后再细化"）：

- `"evidence_missing"` —— ev 里至少一个 turn_id 不在 L1，或者 ev 为空（手工编辑删空证据）
- `"tombstoned"` —— 缺失的 turn_id **全部**能在墓碑文件里找到（P0 只读墓碑、不写墓碑；文件不存在时返回空集，行为与"全部归 evidence_missing"一致，不必等 P2 再补逻辑）

判定规则：`usable = not reasons`。

**注意**：`known` 必须来自 `read_l1(scope)`，也就是"当前还能读到的 L1"，不要另建索引。

### 3.5 代码改动点

**改 `cmd_verify`**（当前约 317–338 行）：

- 用 `parse_fact` 代替直接 `FACT_RE.match`
- 调 `assess_l2(scope)`
- 输出格式保持兼容（`[断链] 第 N 行 证据缺失: ...` 这句不要删，可能有外部脚本在抓）
- 新增汇总行：`校验完成：N 条事实，断链 M 条，可用 K 条`
- 新增 `--json` 参数：stdout 只输出 `assess_l2` 的结构（含 `conflicts`），**人读的 `[断链]`/`[冲突]`/汇总行全部改走 stderr**，否则 stdout 就不是合法 JSON
- 退出码：`broken > 0` 返回 1，否则 0（**保持不变**）
- **无论是否 `--json` 都**把结果原子写入 `state/l2-stale.json`（schema 见 3.6）。L2 文件不存在时也要写一份 `total=0` 的结果，不能提前 `return 0` 把上一次的旧文件留在那里——消费方读到的必须是本次结果，`generated_at` 才有意义
- 写盘用现成的 `_atomic_write()`，它会自动建父目录

**改 `cmd_fact_list`**（当前约 304–314 行）：

- 默认只输出 `usable` 的事实；一条可用都没有时输出 `（无可用事实）`
- 新增 `--all`：全部输出（用 `raw` 原样输出），不可用的行尾追加 `  [stale: <reasons 逗号拼接>]`，带 slot 的再追加 `  [slot: xxx]`
- 新增 `--json`：输出 `assess_l2` 的 `items`（含 `meta`/`missing`/`reasons`）
- 隐藏了事实时，末尾补一行 `（N 条因证据失效未显示，用 --all 查看）`
- 有冲突时，末尾固定补一行 `（slot 冲突 N 组，跑 verify 查看）`。第 10 节要求"冲突必须被看见"，而 agent 日常只调 `fact-list`，不把提示放在这里，冲突就永远只有跑 verify 的人才知道
- 表头 `# L2 事实 · scope=...` 跳过（现在也不输出，保持）

**改 `cmd_stats`**（当前约 186 行起）：

- `L2 事实数` 一行改成：`L2 事实数: N（可用 K，不可用 M）`
- L2 文件不存在时保持原样：`L2 事实数: 0（尚未固化）`
- 有 slot 冲突时补一行 `  slot 冲突 N 组（跑 verify 看详情）`
- 不影响 `count_facts()` 的既有语义（它仍返回总行数）

### 3.6 新增文件：`state/l2-stale.json`

```json
{
  "v": 1,
  "scope": "default",
  "generated_at": "2026-11-30T14:02:11+08:00",
  "total": 12,
  "usable": 10,
  "broken": 2,
  "items": [
    {
      "fac": "FAC-a1b2c3d4e5f6",
      "line": 7,
      "day": "2026-11-27",
      "text": "ControlNet 的 conditioning 注入发生在 UNet 每一层",
      "ev": ["trn_20261127_a3f1"],
      "meta": {},
      "usable": false,
      "reasons": ["evidence_missing"]
    }
  ],
  "conflicts": []
}
```

写入用现成的 `_atomic_write()`（当前约 539 行），不要自己写 tmp+replace。

### 3.7 向后兼容

- 老 L2 行没有 `slot`，`meta` 为空字典，一切照旧
- `l2-stale.json` 不存在时，`fact-list` 直接现算，不依赖它
- `probe.py::count_l2` 的正则是 `^- \d{4}-\d{2}-\d{2} · .+ <!--\s*ev:`，新格式仍然匹配，**不要改 probe.py**

### 3.8 必须新增的测试

新建 `tests/profile/l2/test_stale.py`，至少覆盖：

1. `parse_fact` 解析老格式 → `ev` 正确、`meta` 为空
2. `parse_fact` 解析带 `slot` 的新格式 → `ev` 与 `meta` 都正确
3. `parse_fact` 解析 `ev` 里多个 turn（逗号分隔）→ 拆开
4. `parse_fact` 对非事实行（表头、空行、正文段落）返回 `None`
5. `fact_key` 对同 `(day,text)` 稳定，对改一个字之后不同
6. `assess_l2`：证据齐全 → `usable=True`
7. `assess_l2`：删掉一条 L1 后 → 对应事实 `usable=False`、`reasons=["evidence_missing"]`
8. `assess_l2`：一条事实的多个 ev 里只缺一个 → 仍然 `usable=False`
9. `cmd_fact_list` 默认不输出 stale 行（用 `subprocess` 或直接调函数 + 捕获 stdout）
10. `cmd_fact_list --all` 输出 stale 行并带 `[stale:`

测试用临时目录 + `.study-workspace`，参照 `tests/profile/check/test_probe.py` 的建法。**不要**在临时目录里调 `mem.py init` 之外的重型操作。

### 3.9 验收（手工，必须原样跑一遍）

```powershell
$tmp = Join-Path $env:TEMP ("rl-l2-" + [guid]::NewGuid().ToString("N").Substring(0,8))
New-Item -ItemType Directory -Path $tmp | Out-Null
'{"v":1,"name":"patch-test","sources":["教材"],"lang":"zh"}' | Out-File -Encoding utf8 (Join-Path $tmp ".study-workspace")
Set-Location $tmp

$m = "D:\插件\recalloop\core\scripts\mem.py"
python $m init
python $m note --text "第一轮：讲了 ControlNet 的注入位置"
python $m note --text "第二轮：讲了 prompt 的作用"
python $m fact-list
```

此时用 `mem.py recall --limit 2` 看最后几条 L1 的 `turn_id`（`stats` 只打印记录数和按天计数，**不打印 turn_id**，别照抄旧稿），然后：

```powershell
python $m fact-add --text "ControlNet 的 conditioning 注入发生在 UNet 每一层" --evidence <turn_id_1>
python $m verify
echo "exit=$LASTEXITCODE"      # 期望 0
python $m fact-list            # 期望输出 1 条
# 注意：第一次 fact-add 之前跑 fact-list，期望 "（L2 为空）"

python $m forget --turn <turn_id_1>
python $m verify
echo "exit=$LASTEXITCODE"      # 期望 1
python $m fact-list            # 期望 "（无可用事实）" + "（1 条因证据失效未显示，用 --all 查看）"
python $m fact-list --all      # 期望 1 条，行尾带 [stale: tombstoned]（P2 之后；P0 单跑时是 evidence_missing）
python $m stats                # 期望 "L2 事实数: 1（可用 0，不可用 1）"
```

P0 验收通过的标准：上面每一行的注释都对得上。

---

## 4. P1 · 冲突检测（同 slot 不自动裁决）

### 4.1 目标

给 L2 事实一个可选的稳定语义键 `slot`。同一 `slot` 下出现两条以上可用事实时，标记冲突，**不自动选真、不自动覆盖**。

### 4.2 写入端

`cmd_fact_add` 新增可选参数 `--slot <key>`：

- 写入时追加到注释里：`<!-- ev: trn_a,trn_b; slot: controlnet.prompt_required -->`
- `slot` 的合法性：只允许 `[A-Za-z0-9_.-]{1,120}`，不合法直接报错 `[error] slot 只能包含字母数字和 _ . -` 并返回 2
- 写入前**不检查冲突**。理由：冲突是事实，不是错误，必须能写进去让系统看见它

### 4.3 读取端

`assess_l2` 增加冲突计算：

```python
groups: dict[str, list[dict]] = {}
for item in items:
    slot = item["meta"].get("slot")
    if slot and item["usable"]:
        groups.setdefault(slot, []).append(item)
conflicts = []
for slot, rows in groups.items():
    texts = {r["text"] for r in rows}
    if len(rows) > 1 and len(texts) > 1:
        conflicts.append({"slot": slot, "facs": [r["fac"] for r in rows],
                          "preview": [r["text"][:60] for r in rows]})
```

两个细节：

- **只有 usable 的事实参与冲突判定**。一条已经 stale 的旧结论不该继续制造冲突噪音
- 文本完全相同视为重复写入，不算冲突（`len(texts) > 1`）
- 但 stale 成员不能被**丢掉**：`conflicts[]` 里加一个 `excluded_stale` 字段记住被排除的 fac，`verify` 输出时提示"另有 N 条 stale 未参与判定"。否则"旧结论的证据被 forget + 新结论写入"会表现为"无冲突、单条结论"，一次从未裁决的覆盖被静默包装成了正常状态

### 4.4 输出

`verify` 在断链段之后追加：

```
[冲突] slot=controlnet.prompt_required：FAC-a1b2, FAC-c3d4（2 条并存，需人工裁决）
```

退出码默认**不因冲突变为 1**（保持现有脚本兼容）。新增 `--conflicts-as-error`，带上才把冲突计入失败。

`fact-list` 默认正常输出冲突事实（它们各自都可用），在 `--all` 模式下加标 `  [slot: xxx]`，并在末尾固定补一行 `（slot 冲突 N 组，跑 verify 查看）`。

### 4.5 测试

`test_stale.py` 追加：

1. 两条无 slot 的事实 → 无冲突
2. 两条同 slot、文本不同 → 1 条冲突
3. 两条同 slot、文本相同 → 无冲突（去重）
4. 同 slot 但一条 stale → 不产生冲突
5. `--slot` 传非法字符 → 返回 2，且 L2 文件未被写入

### 4.6 验收

```powershell
python $m fact-add --text "ControlNet 必须配合 prompt" --evidence <id1> --slot controlnet.prompt
python $m fact-add --text "ControlNet 可以不用 prompt" --evidence <id2> --slot controlnet.prompt
python $m verify
# 期望：出现 [冲突] slot=controlnet.prompt ... 退出码仍为 0
python $m verify --conflicts-as-error
# 期望：退出码 1
```

---

## 5. P2 · L1 删除改为墓碑（不重写文件）

### 5.1 目标

让"L1 只追加，永不修改"这句话真的成立。

代价必须先说清楚：forget 的语义从"删除"变成"隐藏"。被抹掉的对话仍然完整躺在 `L1/*.jsonl` 里，任何 grep、备份同步、直接读文件的工具都看得到。墓碑本身也没有完整性保护（2.3 明确不做哈希链），谁能写文件谁就能 append 一条墓碑让事实变 stale。单机个人工具里这是可以接受的取舍，但必须同步改 README 的措辞——现在写的是"删除某会话记忆（先归档）"，实现改成墓碑而文档不改，就是承诺失真。

### 5.2 新数据结构

`L1/_tombstones.jsonl`，一行一个：

```json
{"v":1,"type":"tombstone","target":"trn_20261127_a3f1","scope":"default","sid":"ses_...","msg_ids":["msg_x","msg_y"],"turn_key":"可选，agent-note 记录才有","reason":"user-forget","at":"2026-11-30T14:10:00+08:00"}
```

字段说明：

- `target`：要抹掉的 `turn_id`
- `scope` / `sid`：留着做审计（"这个会话被删过"），将来整会话恢复也靠它们；墓碑按 `turn_id` 全局定位，但记录本身要能追
- `msg_ids`：该轮包含的消息 id，供 `_ingest` 在重放时跳过（关键，否则 `ingest --all` 会把它们再记一遍）
- `turn_key`：仅 `agent-note` 记录有（这类记录 `msg_ids` 为空，只能靠 `turn_key` 挡重录）
- `reason`：固定 `"user-forget"`，将来可扩展
- `at`：带时区

`l1_files()` 必须排除这个文件：

```python
def l1_files() -> list[str]:
    ...
    out = [os.path.join(L1_DIR, n) for n in sorted(os.listdir(L1_DIR))
           if n.endswith(".jsonl") and not n.startswith("_")]
```

用 `_` 前缀做保留名，是最省事的隔离办法。

### 5.3 读取端

`read_l1` 增加过滤：

```python
def load_tombstones() -> dict[str, dict]:
    """返回 {turn_id: tombstone_record}。文件不存在返回 {}。"""
    ...

def read_l1(scope=None):
    tombs = load_tombstones()
    ...
    for rec in rows_raw:
        if rec.get("turn_id") in tombs:
            continue           # 被墓碑覆盖，不再对外可见
```

**注意读取顺序**：墓碑文件必须先读、再过滤，且 `read_l1` 的 `scope` 参数只过滤可见记录，不影响墓碑加载（墓碑是全局的，按 turn_id 定位）。

### 5.3.1 回填防护：`_ingest` 必须认墓碑（原稿漏了这一段）

原稿在 5.2 说 `msg_ids` 是"供 `_ingest` 跳过重录"，但第 5 节没有任何 `_ingest` 的改动——这个字段没有消费方，forget 可以被自动回填绕过。

代码事实：`_ingest` 的去重只看 `cursors[sid].seen`，而这个集合存盘时被硬截断在最近 100 条。正常增量流程不会重录旧消息，但 `mem.py ingest --all`（补录）、游标文件丢失、换机迁移、`--sid` 变化都会从头发一遍，墓碑必须在这里生效。

改法（`_ingest` 内，`slice_from` 定义之前）：

```python
tomb_msgs = tombstone_msg_ids()      # 从墓碑记录里收集 msg_ids

def slice_from(pos: int):
    return [m for m in items[pos:]
            if str(m.get("type", "")) in KEEP_TYPES and m.get("id")
            and m.get("id") not in seen
            and str(m.get("id")) not in tomb_msgs]   # ← 新增
```

不要把墓碑 id 塞进 `seen`：`seen` 存盘时截断到 100 条，墓碑会被挤出去，而且会挤掉真正的去重信息。两条过滤各管各的。

`cmd_note` 同理：note 记录的 `msg_ids` 为空，墓碑只能靠 `turn_key`。在 `cmd_note` 的去重循环之前加一句 `if key in tombstone_turn_keys(): print("[skip] 该条已被 forget（墓碑生效），不重录"); return 0`，并在 `cmd_forget` 写墓碑时带上原记录的 `turn_key`（若存在）。

### 5.4 写入端

`cmd_forget` 改为：

1. 匹配阶段不变（还是要扫全部 jsonl 找目标）
2. **不再写 `.tmp` + `os.replace`**，改成把所有命中的记录写进墓碑文件（追加）
3. 归档文件的逻辑保留（`forget-archive-<stamp>.jsonl`），它是可读的人类备份
4. `--dry-run` 行为不变：只打印将删多少条，不写墓碑也不归档
5. 输出加一行：`已记录墓碑 N 条（L1 原文保留，读取时忽略）`

去重：同一 `target` 重复 forget 时，先 `load_tombstones()` 判断，已存在就跳过并提示 `[skip] 已有墓碑：trn_xxx`。

### 5.5 连带影响（必须在报告里确认）

| 功能 | 变化 |
|---|---|
| `stats` | L1 记录数会**减少**（因为走 `read_l1`）。这是预期行为 |
| `recall` | 被墓碑的记录不再出现 |
| `audit` | 被墓碑的日期可能变成"缺账"，这是预期的诚实结果 |
| `verify` | 引用被墓碑 turn 的事实变成 stale，正是 P0 想要的效果 |
| `probe.py` | 它数的是文件数与行数？见 5.6 的检查项 |

### 5.6 probe.py 必须一起改（已核实，不是假设）

`probe.py::count_l1()` 第 49 行：

```python
if name.endswith(".jsonl"):
```

它对 `L1` 目录下的**每一个** `.jsonl` 文件都会统计文件数和行数，不经过 `mem.py`。`_tombstones.jsonl` 会被算成"第 N 个 L1 文件"，它的每一行墓碑都会被算成"一条 L1 记录"。

后果很具体：抹掉 3 轮对话之后，`probe.py` 会显示 `L1 4 个文件 / 12 条记录`，而真实可见记录是 9 条。**检查工具给出假数字，比不检查更糟。**

因此 P2 必须同时改 `probe.py::count_l1()`：

```python
for name in os.listdir(d):
    if name.endswith(".jsonl") and not name.startswith("_"):
```

`l1_files()`（`mem.py`）与 `count_l1()`（`probe.py`）两处的排除规则必须一致，否则同一个项目在 `mem.py stats` 和 `probe.py` 里会显示两个不同的数字。

改完在测试里断言：写入一条墓碑后，`probe.py` 的 `l1_files` 不变、`l1_records` 不变。

### 5.7 测试

新建 `tests/profile/l2/test_tombstone.py`：

1. `forget --turn` 之后，原 jsonl 文件字节数不变
2. `forget --turn` 之后，`_tombstones.jsonl` 多一行，`target` 正确
3. `read_l1` 不再返回该 turn
4. 重复 forget 同一 turn → 墓碑不重复
5. `--dry-run` → 不写墓碑、不写归档、退出码 0
6. 墓碑文件损坏（一行坏 JSON）→ 其余行仍生效，且 stderr 有 `[warn]`，不崩
7. `l1_files()` 不返回 `_tombstones.jsonl`
8. `probe.py` 在写墓碑前后 `l1_files` / `l1_records` 都不变（原文件未重写、墓碑文件不被计数）
9. 删掉 `cursors.json` 模拟游标丢失，再 `ingest --all` 重放同一批消息 → 不产生新记录（墓碑挡住回填）
10. note 记录被 forget 后，用同样文本再 `note` → 被 `turn_key` 墓碑挡住，L1 记录数不再增加

### 5.8 验收

```powershell
$before = (Get-ChildItem "$tmp\记忆\data\L1\*.jsonl" | Get-Content | Measure-Object -Line).Lines
python $m forget --turn <id1>
$after  = (Get-ChildItem "$tmp\记忆\data\L1\*.jsonl" | Get-Content | Measure-Object -Line).Lines
"before=$before after=$after"     # 期望相等
Get-Content "$tmp\记忆\data\L1\_tombstones.jsonl"
python $m recall --days 30         # 期望看不到该轮
python $m stats                    # 期望记录数减 1
```

---

## 6. P3 · 摘录字面校验（引用要真的支撑结论）

### 6.1 目标

把证据校验从"turn_id 存在"升级到"那句话确实出现在该轮的 excerpt 里"。这是 P0 的能力延伸，不是新范式。

### 6.2 写入端

`cmd_fact_add` 新增可选 `--quote "..."`：

- 必须同时提供 `--evidence`，且 `--quote` 只在**单条** evidence 时可用（多证据时引用歧义无法消除）
- 校验：`quote in l1_record["excerpt"]`，不满足则 `[error] 摘录未出现在该轮记录中` 并返回 2，**不写入**
- 长度限制 1–200 字，超过截断？不，超过直接报错，让用户自己缩短

### 6.3 存储

放侧车文件，别塞进 md 注释（会破坏可读性）：

`state/l2-quotes.jsonl`，一行：

```json
{"v":1,"fac":"FAC-a1b2c3d4e5f6","ev":"trn_20261127_a3f1","quote":"注入发生在 UNet 每一层"}
```

### 6.4 读取端

`assess_l2` 增加第三种 reason：

- `"quote_drift"` —— 侧车里有引用，但当前 L1 的 excerpt 里找不到这句话

比较前必须归一化：`" ".join(quote.split()) in " ".join(excerpt.split())`。`excerpt` 是多条消息 `body.strip()` 后用 `\n` 拼的，用户抄片段时换行、连续空格、标点全半角稍有差异，字面 `in` 就会假失败。

三个必须写进实现与文档的现实约束：

- `excerpt` 上限 800 字符且带 `…[截断]`（`_ingest` 里写死），后半轮的内容永远无法通过 quote 校验。报错信息要区分"确实找不到"和"你的引用落在截断之外"，后者提示换一条更靠前的原文
- 侧车缺失对应条目**不能完全静默**：`verify` 末尾报一行 `[warn] N 条 quote 记录找不到对应事实`。正文一改 fac 就变，quote 会静默失联——这与"降级不能静默"的执行纪律冲突
- quote 只是"有则更强"的附加证据，不是 L2 的准入门槛。L2 的定位是浓缩结论，逐字命中率本来就不可能 100%

### 6.5 测试

`test_stale.py` 追加：

1. `fact-add --quote` 里的话确实在 excerpt 中 → 写入成功
2. 不在 → 返回 2，L2 文件未变
3. 构造一条 excerpt 不含该片段的 L1（测试里直接写夹具 jsonl）→ `assess_l2` 给出 `quote_drift`。不要改成"手工改 L1 的 excerpt"：P2 之后 L1 不可改写，测一个不该存在的场景只会掩盖问题
4. `--quote` 配多个 `--evidence` → 返回 2 并说明原因

### 6.6 验收

```powershell
python $m fact-add --text "..." --evidence <id1> --quote "这句话不在记录里"
# 期望 exit=2，且 L2 没有新增行
python $m fact-add --text "..." --evidence <id1> --quote "<从 stats 或 recall 里抄的真实片段>"
# 期望 exit=0
python $m verify     # 期望无 quote_drift
```

---

## 7. 实施顺序与提交粒度

| 顺序 | 内容 | 依赖 | 预计改动量 |
|---|---|---|---|
| 1 | P0 解析器 + assess + fact-list/verify/stats | 无 | 中（约 120 行） |
| 2 | P1 slot 冲突 | P0 | 小（约 50 行） |
| 3 | P2 tombstone | P0（verify 要用过滤后的 known） | 中（约 80 行） |
| 4 | P3 quote 校验 | P0 | 小（约 60 行） |

每完成一个 P：

1. 跑全量测试：`python -m unittest discover -s tests -v`
2. 跑手工验收脚本
3. 在本文件末尾追加「完成记录」
4. 若仓库受 git 管理，提交一次，message 形如 `feat(l2): P0 stale assessment`

**不要在四个 P 全做完之前改 `VERSION.json`**。全部完成后把 `version` 升到 `0.3.0`、`released` 改成当天（本文件后来追加了 P4/P5，最终停在 `0.4.0`，见末尾完成记录），并在 `TECH.md` 第 4 节补上：

- L2 注释语法（含 `slot`）
- `state/l2-stale.json` 与 `state/l2-quotes.jsonl` 的 schema
- `L1/_tombstones.jsonl` 的 schema，以及"forget = 标记隐藏，原文仍在本机"的说明
- 一句话说明"L2 事实不注入"的结论未变

同步改 `README.md` 与 `VERSION.json`（原稿漏掉，属于承诺失真）：

- `README.md` 中文第 342–343 行与英文第 717–718 行：`forget` 的说明从"删除某会话记忆（先归档）"改成"标记删除（先归档；原文保留在本机，读取时忽略）"
- `README.md` 第 165 行的"L2 事实不自动注入"结论不变，但要补一句"证据失效的事实默认不出现在 `fact-list` 里，用 `--all` 查看"
- `VERSION.json` 的 `capabilities.memory` 补一句 L2 失效管理，`limits` 补"forget 为逻辑删除，原文保留"

---

## 8. 回归清单

### 8.1 必须全绿的测试

```powershell
Set-Location D:\插件\recalloop
python -m unittest discover -s tests -v
```

仓库当前的测试文件如下（已核实，全部必须绿）：

```
tests/test_baseline.py
tests/adapter/test_adapter.py
tests/profile/check/test_probe.py
tests/profile/check/test_samples.py
tests/profile/l2/test_docs.py
tests/profile/mcp/test_mcp.py
tests/profile/spec/test_roundtrip.py
tests/profile/spec/test_schema_pin.py
tests/profile/spec/test_template.py
tests/profile/spec/test_trim.py
```

**一个已知的文档不一致，先记下来不要"修"**：`AGENTS.md` 第 4 节硬约束第 4 条提到 `test_mastery.py`，但本仓库的 `tests/` 下没有这个文件。这属于文档与仓库不同步，不在本次改动范围内；如果执行过程中确认它确实缺失，在交付报告的「遗留问题」里记一条即可，不要为了对齐文档而新建一个空测试。

### 8.2 手工场景（每个 P 都要重跑）

```powershell
Set-Location D:\插件\recalloop
python core\scripts\probe.py           # 期望不崩，退出码 0 或 1（未定位时 1 是正常的）
```

在临时课程目录里：

```powershell
python $m init
python $m stats
python $m recall
python $m digest --hours 1
python $m fact-list
python $m verify
python $m profile --build          # 确认新增的 profile 功能未受影响
python $m audit --days 7
```

任何一条出现 traceback，都算 P 未完成。

### 8.3 边界检查

- 空 L2（没有 md 文件）→ `fact-list` 输出"（L2 为空）"，`verify` 退出 0
- L2 只有表头没有事实行 → 不崩
- `L1/` 目录不存在（新装）→ `read_l1` 返回 `[]`，不崩
- `_tombstones.jsonl` 不存在 → `load_tombstones` 返回 `{}`
- 一条事实的 `ev` 为空（手工编辑造成）→ 视为 stale，reason `evidence_missing`，不要抛异常

---

## 9. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 改 `FACT_RE` 破坏老数据 | 本规格**不要求改** `FACT_RE`，只新增 `parse_fact`。若你确实要改，先跑 `test_docs.py` 与 `probe.py` |
| `fact-list` 默认行为变了，用户以为事实丢了 | 输出末尾加一行提示：`（N 条因证据失效未显示，用 --all 查看）` |
| `stats` 数字变小引起误解 | 在 `stats` 输出里加注释行：`# 墓碑与失效事实不计入可用数` |
| 墓碑文件被误删导致删除失效 | 归档文件（`forget-archive-*.jsonl`）仍保留，可人工重建墓碑 |
| `probe.py` 把墓碑文件当 L1 统计 | 5.6 已要求先读实现再改，`l1_files()` 用 `_` 前缀排除 |

回滚方式：每个 P 的改动集中在 `mem.py` 的少数函数 + 一两个新文件。删掉新文件、还原函数即可，不需要迁移数据。

---

## 10. 一句话验收标准

**改动做完之后，"证据失效"必须立即、自动、不可忽略地反映在 `fact-list` 的默认输出里；而"冲突"必须被看见但不由系统裁决。**

如果 `verify` 仍然只是打印一行字然后放行，这个补丁就没做成。

---

## 附录 A · 评审修订记录（2026-11-30）

本文件在开工前经一次代码级评审（逐条对照 `mem.py` / `probe.py` / `test_docs.py` / `brief.py` / `paths.py`），以下条目已按评审结论修订：

| # | 原稿问题 | 修订 |
|---|---|---|
| A1 | P2 定义了墓碑 `msg_ids` 却没有消费方，`ingest --all` 可以回填 | 新增 5.3.1：`slice_from` 过滤墓碑 msg_ids；`cmd_note` 用 `turn_key` 挡住重录 |
| A2 | 3.4 的 items 不含 `meta`，4.3 却读 `item["meta"]` | items 增加 `meta`/`raw`/`missing`，`l2-stale.json` 同步 |
| A3 | 3.9 用 `stats` 找 turn_id，`stats` 根本不打印 | 改为 `recall --limit 2`，并补第一次 `fact-list` 的期望值 |
| A4 | 3.5 落盘规则"仅当 `--json` 未指定时也写"语义不通 | 改为"无论是否 `--json` 都写"；规定 `--json` 时人读行走 stderr、空 L2 写 `total=0` |
| A5 | `fact_key` 只用 `(day, text)`，同日同文不同证据会撞 | 证据集合并入哈希；`--quote` 失联要报 `[warn]` |
| A6 | `reasons: "tombstoned"` 承诺 P2 细化，第 5 节没有落点 | 两种 reason 在 P0 就实现完整（P0 只读墓碑） |
| A7 | 冲突只取 usable 成员，stale 退出后冲突消失得太安静 | `conflicts[]` 增加 `excluded_stale` 并在 verify 提示 |
| A8 | 第 10 节要求"冲突必须被看见"，`fact-list` 却不提示 | `fact-list` 末尾固定补冲突提示行 |
| A9 | P3 的"逐字包含"忽略 800 字截断与换行差异 | 6.4 增加归一化与截断提示；6.5 测试改为构造不含片段的 L1 |
| A10 | 文档清单漏了 README 与 `VERSION.json`，隐私语义变化没人写 | §7 补 README 两处与 capabilities；5.1 说明"删除 → 隐藏" |
| A11 | 三个纯函数放在 `mem.py` 里无法单测（模块级 `require_root()`） | 新文件 `core/scripts/l2fact.py`，`mem.py` / `probe.py` / 测试共用 |
| A12 | 未说明墓碑文件增长、以及 forget 后没有重挂证据的通道 | 见附录 B |

## 附录 B · 已知限制与后续版本（本次不做）

1. **墓碑无完整性保护**：能写文件就能隐藏事实。个人单机工具先接受，写进 README 的已知限制。
2. **墓碑只增不减**：`_tombstones.jsonl` 每条一行，长期使用会读放大。墓碑不是证据链，后续版本可以按 `target` 去重后原子重写（用 `_atomic_write`），不必保留历史。
3. ~~forget 会连带作废引用它的所有 L2 结论，且没有修复通道~~ —— **0.4.0 已解决**：`fact-rebind` 重挂证据、`fact-remove` 明确移除，两者都只追加侧车记录，不改 L2 正文。`fact-keep`（证据缺失但人工确认结论仍成立）没有做，`fact-remove` 覆盖了同类需求，暂不单列。
4. **检索侧不受本补丁保护**：默认素材目录（`教材/资料/笔记`）不含 `记忆/`，但如果用户把 `记忆` 写进 `.study-workspace` 的 `sources`，stale 事实仍可能通过 `retrieve.py` 进入上下文。P0 不管这一层，需要在文档里写明前提。

## 完成记录

（由执行者逐 P 追加，格式见 0.4）

### P0 完成 — 2026-11-30

改动文件：

- `core/scripts/mem.py`：`l1_files`、`load_tombstones`、`tombstone_msg_ids`、`tombstone_turn_keys`、`read_l1`、`FACT_RE`（改为引用 l2fact）、`l2_facts`、`assess_l2`、`_stale_payload`、`write_stale`、`cmd_stats`、`cmd_fact_list`、`cmd_verify`、`build_parser`
- `core/scripts/probe.py`：`count_l1`（排除 `_` 前缀，与 `l1_files` 同规则）
- `README.md`：L2 不注入段落补 `--all` 语义；中英文命令表的 `forget` 说明
- `TECH.md`：L1 / L2 / state 三处数据契约

新增文件：`core/scripts/l2fact.py`、`tests/profile/l2/test_stale.py`

测试：`python -m unittest discover -s tests -p "test_*.py"` → 76 tests, OK（0 failed）

手工验收（临时课程，逐条对上 3.9）：

```
$ mem.py fact-list            → （L2 为空）
$ mem.py verify               → 校验完成：1 条事实，断链 0 条，可用 1 条（exit=0）
$ mem.py forget --turn trn_…  → 已标记删除 1 条（L1 原文保留…）
$ mem.py verify               → [断链] 第 3 行 证据缺失: trn_…（exit=1）
$ mem.py fact-list            → （无可用事实）/（1 条因证据失效未显示，用 --all 查看）
$ mem.py fact-list --all      → … [stale: tombstoned]
$ mem.py stats                → L2 事实数: 1（可用 0，不可用 1）
$ python probe.py             → L1 1 个文件 / 2 条记录
```

`state/l2-stale.json` 落盘内容与 3.6 一致（`total`/`usable`/`broken`/`items[].meta`/`conflicts`/`generated_at`）。

遗留问题：`AGENTS.md` 第 4 节提到的 `test_mastery.py` 在本仓库确实不存在，与 8.1 的判断一致，未新建空测试。

### P2 完成 — 2026-11-30

与 P0 同一轮交付（P0 的 reason 分类已经只读墓碑，P2 只是补上写入端，分开提交反而会留下"读了永远不会被写的文件"的中间态）。

改动文件：

- `core/scripts/mem.py`：`cmd_forget`（改为写墓碑 + 归档，不再 `.tmp` + `os.replace`）、`_ingest`（`slice_from` 过滤墓碑 `msg_ids`）、`cmd_note`（`turn_key` 墓碑挡重录）
- `core/scripts/probe.py`：见 P0

新增文件：`tests/profile/l2/test_tombstone.py`

测试：同上，76 tests, OK

手工验收（逐条对上 5.8）：

```
L1 原始行数 = 2（两条 note 都在，墓碑不改写）
墓碑 = {"v":1,"type":"tombstone","target":"trn_…","scope":"default","sid":"agent",
        "msg_ids":[],"reason":"user-forget","at":"…","turn_key":"…"}
$ mem.py recall --limit 2     → 看不到被抹掉的轮次
$ mem.py stats                → L1 记录数: 1
$ python probe.py             → L1 1 个文件 / 2 条记录（墓碑不计数）
```

补充用例（5.7 第 8–10 条）：删掉 `cursors.json` 后 `ingest --all` 重放不产生新记录；note 记录被 forget 后同文本再 note 被拦住；墓碑文件坏行只 `[warn]` 不中断。

遗留问题：无（附录 B 的 4 条属于后续版本，不在本次范围）。

### P1 完成 — 2026-11-30

改动文件：

- `core/scripts/mem.py`：`SLOT_RE`、`cmd_fact_add`（`--slot` 合法性校验 + 写入注释）、`build_parser`
- 读取端已在 P0 落地（`l2fact.assess` 的冲突计算、`excluded_stale`、`verify`/`fact-list` 输出），本步只补写入端

测试：`tests/profile/l2/test_stale.py` 新增 4 例（写入格式、非法 slot 不落盘、冲突可见且不裁决、`--conflicts-as-error`）

手工验收（逐条对上 4.6）：

```
$ fact-add … --slot controlnet.prompt   （两条结论相反）
$ verify          → [冲突] slot=controlnet.prompt：FAC-…, FAC-…（2 条并存，需人工裁决） exit=0
$ verify --conflicts-as-error           → exit=1
$ fact-add … --slot "bad key"           → [error] slot 只能包含字母数字和 _ . -  exit=2（L2 未写）
$ fact-add … --slot <121 字符>          → exit=2
```

遗留问题：无。

### P3 完成 — 2026-11-30

改动文件：

- `core/scripts/l2fact.py`：`normalize`、`assess` 增加 `quotes`/`excerpts` 入参与 `quote_drift`、返回值增加 `orphan_quotes`
- `core/scripts/mem.py`：`l2_quotes`、`append_quote`、`assess_l2` 传入摘录、`cmd_fact_add` 的 `--quote` 校验与侧车写入、`cmd_verify` 的孤儿提示、`_stale_payload` 增加 `orphan_quotes`、`build_parser`

新增文件：无（侧车是运行时文件 `state/l2-quotes.jsonl`）

测试：`tests/profile/l2/test_stale.py` 新增 5 例（必须命中、空白归一化、单证据限制、长度限制、`quote_drift`、孤儿提示）

手工验收（逐条对上 6.6）：

```
$ fact-add … --quote "这句话不在记录里"  → [error] 摘录未出现在该轮记录中  exit=2（L2 未变）
$ fact-add … --quote "注入发生在 UNet 每一层" → 已写入 L2 / 已记录摘录（FAC-…） exit=0
$ verify                                 → 无 quote_drift
$ 手工改正文一个字                        → verify: [warn] 1 条 quote 记录找不到对应事实
```

遗留问题：`excerpt` 超过 800 字符会带 `…[截断]`，落在后半段的引用无法通过校验——报错信息已经区分这种情况并提示换更靠前的原文（附录 B 第 4 条与此无关，属检索侧）。

### 发布 — 2026-11-30

- `VERSION.json`：`0.3.0` / `released: 2026-11-30`；`capabilities` 增加 `l2_integrity`；`limits` 增加"forget 是逻辑删除"
- `TECH.md`：版本历史补 0.3.0；state 表补 `l2-quotes.jsonl`
- `README.md`：L2 段补 `--slot` / `--quote` 语义；中英文 `forget` 说明已在 P2 改完
- 全量测试：85 tests, OK

### P4 完成 — 2026-12-01

`fact-rebind`：把一条事实的证据重挂到新的 L1 轮次，解决"forget 之后结论永久下架、`verify` 永久为红"的死局。

设计取舍：不改 L2 正文，走侧车 `state/l2-rebind.jsonl`（`{v, fac, old_ev, new_ev, reason, at}`），后写覆盖先写。理由有三：md 的"一行一句"可读性不能破坏；改 md 要重写文件，和 L1 的追加原则形成不一致；侧车天然留下"谁在什么时候把证据从哪换到哪"的审计链。

改动文件：

- `core/scripts/l2fact.py`：`assess` 增加 `rebinds` 入参；重挂后以 `new_ev` 作为有效证据判定，输出 `rebound_from`/`rebound_to`/`effective_ev`；`orphan_rebinds` 检出侧车与正文漂移
- `core/scripts/mem.py`：`_load_fac_sidecar`、`l2_rebinds`、`_append_sidecar`、`cmd_fact_rebind`、`assess_l2` 传参、`cmd_verify` 输出 `[rebind]` 行、`_stale_payload` 增字段、`build_parser`
- `tests/profile/l2/test_repair.py`（新建）

验收要点：

```
$ fact-rebind --fac FAC-7314b2af2528 --evidence trn_… --reason 旧轮次已删除
已重挂证据：FAC-…  trn_旧 → trn_新
$ verify        → [rebind] FAC-…：trn_旧 → trn_新 / 断链 0 / exit=0
$ fact-list     → 事实重新可见，行尾带 [rebind: trn_旧 → trn_新]
$ stats         → 可用 1
```

边界：`--quote` 可选，给了就顺带把摘录改挂到新证据并重新校验；没给但旧 quote 还挂在旧证据上时，`verify` 报 `[warn] … 条 quote 挂在旧证据上`，不静默。

### P5 完成 — 2026-12-01

`fact-remove`：明确移除一条事实，让 `verify` 能恢复绿色，而不是被一条不再成立的结论永久拖红。

- 侧车 `state/l2-removed.jsonl`（`{v, fac, reason, at}`），重复移除 `[skip]`，L2 正文保留
- `assess` 把移除的事实排除出 `broken` 与冲突判定，`reasons=["removed"]`，`fact-list` 默认不显示、`--all` 标 `[removed]`
- `stats` 只在有移除时追加 `，已移除 N`，不改变无移除时的输出（既有断言不动）
- 未知 fac 返回 2 且不写侧车

### 发布 — 2026-12-01

- `VERSION.json`：`0.4.0` / `released: 2026-12-01`；`capabilities.l2_integrity` 与 `limits` 补两条修复命令
- `TECH.md`：L2 数据契约补修复语义；state 表补 `l2-rebind.jsonl`、`l2-removed.jsonl`；版本历史补 0.4.0
- `README.md`：命令表中英文各补两行；L2 段补修复通道说明
- 全量测试：97 tests, OK

### 未完成

无。四个 P 加 P4/P5 全部落地。附录 B 余下 3 条（墓碑完整性、墓碑增长、检索侧前提）属于后续版本，不在 0.4.0 范围。
