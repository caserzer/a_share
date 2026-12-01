# EP47 第 2 版历史执行

在本目录执行以下命令。使用原项目 Python 环境、g++ 及本机已封存的 EP30、EP36–EP46 面板。所有实验产物在本目录及 results/ 中。上级 README.md、config.yaml 与两版指纹是登记原件。

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 ../code/verify_registration.py
python3 ../tests/test_registration.py
python3 code/source_summary47.py
python3 code/verify_account47.py
python3 code/features47.py
python3 code/h1.py
python3 code/h1_realized.py
python3 code/mechanism47.py audit
python3 code/models47.py 300
python3 code/legacy47.py
python3 code/books47.py 300
python3 code/models47.py mid
python3 code/books47.py mid
python3 code/inference47.py
python3 code/checks47.py
python3 code/action_audit47.py
python3 code/attribution47.py
python3 code/statistics47.py
python3 code/intraday47.py
python3 code/mechanism47.py matching
python3 code/validate47.py
python3 code/report47.py
python3 code/provenance47.py
```

本次另获授权通过 Tushare 官方 dividend 接口读取支付日、实施公告日及送转上市日等历史条款。复核时直接读取 sources/dividend/ 下的压缩原响应。distributions.py 可在有对应服务权限的环境按缺失证券补取。清单包含行情、交易状态、资金账、申万分类、两档股本快照、分红原件与模型基线。绝对路径依赖见 code/paths47.py。

每个资金档、实验臂及历史段独立保存 daily、orders、targets、actions 与状态。日期以本地交易日历为准。orders 中券商计划及实成股数会在同笔外部订单的各内部袖行重复，外部金额采用逐袖 external_shares 汇总，手续费按各袖实际分配汇总。各费种的券商总额只在该笔的一行计入。持有仓位遇未解决的数据缺口时，status.json 和 book_gaps.csv 给出日期及证券，统计按真实可估窗口结算。分段删月及重抽样采用登记引用的 EP46 函数。

来自同期 EP46 的五分钟原始试点、证券主档、开盘前除权参考行情和旧版申万一级字典已按字节封存于 sources/ep46_followup_v2/，来源和指纹见 [补充数据来源](supplemental_sources.csv)。两次全流程重放中共有 246 份共同的数值产物，逐文件 SHA-256 相同，见 [重放核验](replay_parity.csv)。
