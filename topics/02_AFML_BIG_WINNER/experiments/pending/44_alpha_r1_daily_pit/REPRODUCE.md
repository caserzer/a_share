# EP44 数据、复算与验收

从仓库根目录运行。EP36 私有市场面板、EP38 本机行情缓存、EP30 封存复权源、EP32 行业历史及 EP40–43 输入沿用现有目录。全量统计运行使用本项目 Python 环境、NumPy、SciPy、Pandas、PyArrow 与 C++17 编译器。原始登记已独立封存，SHA-256 与仓库提交见 [配置](config.json)。[登记原件](REGISTRATION.md) · [输入哈希](outputs/sources/input_inventory.csv)

## 核对已有结果

```bash
ep=topics/02_AFML_BIG_WINNER/experiments/pending/44_alpha_r1_daily_pit
py=topics/02_AFML_BIG_WINNER/.venv/bin/python
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MPLCONFIGDIR=/tmp/ep44mpl
"$py" "$ep/code/verify44.py" --seal
```

验收逐一检查12个股票池评分表、成熟时钟、800非300的集合关系和96,000条抽样标签，检查636个统计账户规格的全部日账与交易表元数据，并从两个原始日净值独立复算67个主配对月、删三月和区间。[统计检验](outputs/inference/primary.csv) · [运行验收](verification.json) · [文件哈希](artifact_hashes.csv)

## 重建统计信号和账户

以保留同一上游文件的研究副本重建。以下变量沿用上方命令。账户程序会复用已经写入完成收据的数据，比较代码或切换输入版本时应使用新的结果目录。计算次序反映数据依赖。

```bash
"$py" "$ep/code/source_audit44.py"
for pool in 300 800; do
  "$py" "$ep/code/account44.py" audit "$pool"
  "$py" "$ep/code/prepare_signals.py" "$pool"
done
for pool in 300 800 800ex300; do
  "$py" "$ep/alpha101/materialize.py" "$pool"
done
"$py" "$ep/alpha101/verify_formulas.py"
for family in r78 alpha101; do
  for h in 5 10; do
    "$py" "$ep/code/signal_engine.py" all "$family" "$h"
    "$py" "$ep/code/audit_masks44.py" "$family" "$h"
    for pool in 300 800 800ex300; do
      "$py" "$ep/code/contributions44.py" "$family" "$h" --pools "$pool"
      "$py" "$ep/code/score_audit44.py" "$family" "$h" "$pool"
      "$py" "$ep/code/account44.py" run "$pool" --family "$family" --signal-h "$h"
    done
  done
  "$py" "$ep/code/daily_vwap44.py" "$family"
done
"$py" "$ep/code/account_summary44.py"
"$py" "$ep/code/paired44.py"
"$py" "$ep/code/economics44.py"
```

`signals/<因子库>/h<标签期限>/`（位于 outputs 下）保留季度模型、训练截止、每日候选表现、四项状态的近邻与随机抽样日期、启用名单、逐股分数和贡献。账户明细按因子库、股票池、预测期、持有期、席位、策略、费率、独立段定位。成交记录提供子账户、股票、前后份额、委托、净流量和费用，两侧费用在证券净额成交后扣除。[信号及贡献重建](SIGNALS.md) · [账户字段说明](ACCOUNTING.md)

`outputs/score_quality` 先对完整可选股集合取预测 D10，再在有标签的股票中按实际收益由低到高分十档。表列出逐档占比和未知标签个数。分段摘要只纳入入场与标签到期均在本段内的信号日，逐日原表保留全部收盘信号。RankIC 在有效预测与实际收益配对上采用平均秩，和信号引擎独立输出逐日核对。净值的年收益、配对月收益和股票排序指标各用本身的可比分母。

日均价敏感性从当日原始成交额除以成交股数得到全天均价，用同日原始与复权开盘的比例换算到持仓计量单位，并用原始日内高低价校验。量额或观测范围不符时，该标的当日均价委托受阻，既有开盘可买卖条件仍生效。涉及公司行动转换的头寸沿用既有公司行动记录的价格。收盘估值沿用主账。此处观察的是更换成交时点假设后的结果。[均价有效覆盖](outputs/daily_vwap/price_coverage.csv) · [均价账户](outputs/daily_vwap)


## 作者权重回放

模型四个 BF16 分片和作者实现均有固定版本。逐日使用与统计臂相同的沪深300四项状态、当季候选和成熟训练 IC。正式提示要求自然选择0至10项，保留实际原始响应、提示和哈希。季度候选说明和状态文本见各日归档。作者输入、GPU 环境、缓存与重建入口见[作者臂说明](alpha101/README.md)。先生成逐日评分，账户及配对汇总按[账本说明](ACCOUNTING.md)生成，先运行 `code/author_transfer44.py` 转移已冻结名单，各池分别执行 `code/author_account44.py <池>`，再运行 `code/author_summary44.py` 汇总账户，使用 `code/author_integrity44.py` 核查1,391份正式响应的提示哈希、选项数量、三池得分和账本版本。较早的提示试跑、标准模板吞吐探针与正式账户有各自目录。
