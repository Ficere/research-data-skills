# 科研数据分析报告（analysis report）

- case_id：`SYN-ANALYSIS-01`；分析脚本：`generated/analysis.py`（plan sha256 `9a911f2372d6…`，lib sha256 `19f31271ec4b…`）
- 执行：退出码 0；请求 12 个，成功 12，错误 0；Python 3.14.6；依赖：仅标准库；随机种子：无（确定性）
- 口径：缺失值按缺失排除（不当作 0、不填补）；回归用完整案例（listwise）；显著性检验为 Welch t（两组）或单因素 ANOVA（多组）；相关为 Pearson（附 Spearman）；全部数值可由 `verify_results.py` 从原始输入重算。

## 1. 数据集

| 数据集 | 类型 | 行 | 列 | 缺失格 | 重复行 |
|---|---|---:|---:|---:|---:|
| lab.db::sensors | sqlite | 6 | 3 | 2 | 1 |
| wine.sqlite::wine | sqlite | 178 | 14 | 0 | 0 |
| concrete.csv | csv | 1030 | 9 | 0 | 0 |
| iris.csv | csv | 150 | 6 | 2 | 0 |
| wine.csv | csv | 178 | 14 | 0 | 0 |

## 2. SQLite 与 CSV 快照交叉核对

- `wine.sqlite::wine` 与 `wine.csv`：行数一致=true，数值列和一致=true

## 3. 分析结果（逐请求）

### R1 [numeric_profile] iris.csv

| 列 | n | 缺失 | 均值 | 中位数 | 标准差 | 最小 | 最大 |
|---|---:|---:|---:|---:|---:|---:|---:|
| sepal_length | 150 | 0 | 5.791973333333334 | 5.854 | 0.6710610545110123 | 4.311 | 7.193 |
| sepal_width | 148 | 2 | 3.0770202702702703 | 3.0175 | 0.33050473603066866 | 2.149 | 3.913 |
| petal_width | 150 | 0 | 1.1745133333333333 | 1.323 | 0.7340702902966424 | 0.05 | 2.205 |

### R2 [group_compare] iris.csv

- 指标 `petal_length` 按 `species` 分组（3 组，n=150）
  - setosa: n=50, mean=1.44286, median=1.416, stdev=0.2546133531294789
  - versicolor: n=50, mean=4.20164, median=4.182, stdev=0.2444786840171869
  - virginica: n=50, mean=5.52246, median=5.471500000000001, stdev=0.29267138429247486
  - 单因素 ANOVA F=3091.323880314525（df=2,147），p=7.878213105348785e-121

### R3 [correlation] iris.csv

| x | y | Pearson r | p | n | Spearman rho |
|---|---|---:|---:|---:|---:|
| sepal_length | petal_width | 0.8859074338 | 3.114930537e-51 | 150 | 0.8248817039 |

### R4 [regression] concrete.csv

- 响应 `compressive_strength` ~ cement + slag + fly_ash + water + superplasticizer + coarse_aggregate + fine_aggregate + age；n=1030（缺失丢弃 0）；R²=0.9998041985，adj-R²=0.9998026643，RMSE=4.162792071；intercept=10.26009777
  - cement: 2.2011747319349784
  - slag: 1.002496980907871
  - fly_ash: 0.8023439748573727
  - water: -1.4009967544611048
  - superplasticizer: 0.5977024874143755
  - coarse_aggregate: 0.2987628149099736
  - fine_aggregate: 0.20006295200542276
  - age: 0.14947165476442464

### R5 [regression] wine.csv

- 响应 `alcohol` ~ flavanoids + proline；n=178（缺失丢弃 0）；R²=0.7647221657，adj-R²=0.7620332761，RMSE=0.4167116435；intercept=10.27333203
  - flavanoids: 1.19306758662122
  - proline: 0.0015237197935105086

### R6 [group_compare] iris.csv

- 指标 `petal_width` 按 `species` 分组（2 组，n=100）
  - setosa: n=50, mean=0.22382000000000002, median=0.2165, stdev=0.07938068700501247
  - versicolor: n=50, mean=1.31054, median=1.323, stdev=0.0817198324790755
  - Welch t=-67.44891128348439（df=97.91746130118283），p=6.8952306117266025e-84（setosa, versicolor）

### R7 [missing_report] lab.db::sensors

- 缺失格 2/18（11.1111%）；重复行 1；缺失不当作 0、不填补
  - temperature: 1（16.6667%）
  - pressure: 1（16.6667%）

### R8 [sql_query] 

- SQL：`SELECT cultivar, COUNT(*) AS n FROM wine GROUP BY cultivar ORDER BY cultivar`；返回 3 行；列：['cultivar', 'n']
  - {'cultivar': 1.0, 'n': 59}
  - {'cultivar': 2.0, 'n': 71}
  - {'cultivar': 3.0, 'n': 48}

### R9 [categorical_profile] iris.csv

- species（3 类）：setosa=50、versicolor=50、virginica=50

### R10 [dataset_overview] wine.csv

- 行数 178，列数 14，重复行 0；列类型：alcohol(number)、malic_acid(number)、ash(number)、alcalinity_of_ash(number)、magnesium(number)、total_phenols(number)、flavanoids(number)、nonflavanoid_phenols(number)、proanthocyanins(number)、color_intensity(number)、hue(number)、od280_od315(number)、proline(number)、cultivar(number)

### R11 [correlation] wine.csv

| x | y | Pearson r | p | n | Spearman rho |
|---|---|---:|---:|---:|---:|
| alcohol | proline | 0.2180957262 | 0.003449560113 | 178 | 0.2149144482 |
| alcohol | flavanoids | 0.853512304 | 1.048467644e-51 | 178 | 0.8402641279 |
| proline | flavanoids | 0.03260849734 | 0.6656676389 | 178 | 0.07050456153 |

### R12 [sql_overview] 

- 表 `wine`：178 行，列 alcohol(REAL)、malic_acid(REAL)、ash(REAL)、alcalinity_of_ash(REAL)、magnesium(REAL)、total_phenols(REAL)、flavanoids(REAL)、nonflavanoid_phenols(REAL)、proanthocyanins(REAL)、color_intensity(REAL)、hue(REAL)、od280_od315(REAL)、proline(REAL)、cultivar(REAL)

## 4. 验证与失败处理

- `verify_results.py`：PASS（40 项检查，失败 0，跳过请求 0）
- 执行日志 `execution_log.json`：命令、退出码 0、环境、代码哈希；逐请求错误隔离，失败不吞、不猜值。
- 限制：完整案例回归会丢弃含缺失的行；相关/差异仅说明统计关联，不做因果解释；SQLite 只读查询；分布假设（ANOVA/ t 检验）未做正态性/方差齐性检验，p 值仅供参考。

SUMMARY_COUNTS: requests=12; ok=12; errors=0; datasets=5; checks=40; failed=0
