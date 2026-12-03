# EP51 本地复现

从仓库根目录执行。使用项目现有 Python 环境与登记的本地数据。原运行对应仓库 HEAD 为 `ca33a5e99256cf0350d71b75947b8062ef71466f`。EP51 执行代码与结果的实际内容由本交付目录的清单绑定。输入明细与文件哈希在 EP50 的 `followup_r1/results/F0/input_hashes.csv`，EP51 登记清单散列为 `3077b795e7ffc54f8910fae1bee4439c67f289661814781ccd2a8b50f9156239`。

```bash
set -e
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 ARROW_NUM_THREADS=1
export MPLCONFIGDIR=/tmp/ep51-mpl
py=topics/02_AFML_BIG_WINNER/.venv/bin/python
ep=topics/02_AFML_BIG_WINNER/experiments/pending/51_h5_weight_bandwidth_and_drawdown
run="$ep/execution_r1"
code="$run/code"

"$py" "$ep/code/verify_registration.py"
"$py" -m pytest -q -p no:cacheprovider "$ep/tests" "$code/test_proxy_marks51.py"
"$py" "$code/run51.py" controls --workers 9
"$py" "$code/parity51.py"
"$py" "$code/run51.py" diagnostics --workers 12
"$py" "$code/run51.py" drifts --workers 12
"$py" "$code/run51.py" binding --workers 22
"$py" "$code/run51.py" frequency --workers 2
"$py" "$code/matrix51.py"
"$py" "$code/frictions51.py"
"$py" "$code/diagnostics51.py"
"$py" "$code/attribution51.py"
"$py" "$code/activity51.py"
"$py" "$code/supplement51.py"
"$py" "$code/charts51.py"
"$py" "$code/validate51.py"
```

分片写完并通过逐袖账务核算后，以目录重命名原子提交。相同输入下再次执行会跳过已有完成回执的账户。要从零独立复现，可在保留相同上游路径的独立检出中只放入本交付的 `code/`，并创建 `execution_r1/results/F0/`。全量数值结果按键比较，工作进程完成顺序可能改变物理文件的行序。

`results/run_register.parquet` 给出名义行、登记键、实际资金流水来源及回执哈希。每个网格和诊断分片的 `receipt.json` 记录输入及各文件 SHA-256。通过 `grid51.ledger(key, table)` 读取独立或共享表，表名包括 daily、sleeves、custody、actions、orders、flows、corridor、transfers。对于 8,011 个全程未触边的正目标独立键，corridor 来自本键，其余表按 receipt 的 ledger_source 和 files 读取。逐日日期与交易日索引在 daily，证券索引可与 EP49 封存的 symbols.csv 对齐。

`grid_metrics` 内的 net 为含终端开盘费后收益。net_年份、excess_年份、excess_close 均按同窗普通收盘比较，excess 为策略累计收益减沪深 300 全收益指数累计收益。各比例以 1 代表 100%。full_depth、seg1_depth、seg2_depth 和 relative_depth 是正数表示的回撤。h5_weight、股票与现金均值及 h5_above_50_days 使用普通收盘，同时给出含终端的 H5 最大权重和天数。terminal 指登记的合格开盘操作后估值。h5_stock_to_leg 对无本金腿记缺值。成交率分母取全部原计划。报价缺失、按原需求合单的整手差额、保护价约束和现金裁剪、已申报未成交金额按同一参考价分列。

`results/attribution/` 的 lots.parquet 以交易日、袖、券及买入轮换日标识。各对照用自己的峰日整户净值折算。行业按期初持股市值日合计计算覆盖率，正负证券及行业贡献同时保留。每笔划拨后的收益用接收和来源腿各自剔除跨腿流入后的日收益连乘。

可在本交付目录执行 `sha256sum --quiet -c delivery.sha256` 核验所有交付文件。封存前的控制运行日志也保留在 F0，其中首次遗漏了 EP48 派生订单阶段表的重建，最终七表比对见 `results/F0/ep48_native/parity.json`。
