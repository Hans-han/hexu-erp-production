# 吉客云只读库存和结算任务

新增模板默认不启用。前端和镜像任务不持有应用密钥。若服务器已有同类定时任务，仅保留一个执行入口，避免重复扣减调用额度。

| 任务模板 | 北京时间 | 每轮上限 | 每日上限 | 正式快照 |
| --- | --- | ---: | ---: | --- |
| hexu-sales.timer | 05:20、11:20、17:20、23:20 | 20 | 80 | orders.sqlite3 |
| hexu-stock.timer | 00:05、04:05、08:05、12:05、16:05、20:05 | 10 | 60 | catalog.json |
| hexu-financial.timer | 08:35、14:35、20:35 | 20 | 60 | finance.json、finance-links.json |
| hexu-settlement.timer | 07:35 | 20 | 20 | settlement.json |
| 可选 hexu-price-read.timer | 授权日 00:45、08:45、16:45 | 21 | 63 | retail-price1.json |

销售、库存、财务和结算四路合计每天最多 **220 次**。若另有零售价任务，按每次 1 次价类校验及最多 20 批规格查询计算，五路合计上限 **283 次**。按每天 300 次预算测算，分别留出 80 或 17 次余量。该测算不包含人工补采、重启重跑、其他程序或共享应用的请求。实际余量以吉客云后台为准。

库存任务每 4 小时运行一次，每轮最多 5 页增量和 5 批条码，所有请求合计最多 10 次。增量读到第 5 页仍未确认完整时，保留已发布快照和私有断点。下轮先核对首尾页，再继续同一窗口，复查也计入分页上限。仅更新已初始化且已确认归属的目录，缺失初始快照则停止。

库存过期标准仍为 4 小时。每轮的水位会预留一分钟，调度、分页续采和更新也需要时间。在新快照发布前仍可能短时过期，积压时过期时间会更长。库存预占确认和零售参考价更新不跳过时效校验。

财务单号关联复用销售财务单响应，无额外查询。结算每轮读取含当天的 42 个自然日，活跃和归档共需至少 12 次请求。未确认分页完成、旧单无故缺失或账套不一致时保留旧文件。

## 采集配置

沿用现有受限账号 hexu-stock 和 systemd 的 LoadCredential。用现有发布目录、应用凭证文件、单主体财务配置和已授权的北京时间截止时刻替换服务模板中的 __RELEASE__、__CREDENTIAL__、__CONFIG__ 和 __UNTIL__。截止时刻格式为 YYYY-MM-DD HH:MM:SS。库存服务无需财务配置。每次请求前检查授权截止时间，过期停止。

正式快照目录 /var/lib/hexu-inventory 由采集账号管理，沿用 2750 和只读 Web 组，快照 0640，续采临时文件 0600。配置和凭证须为受控普通文件，不对其他用户开放。

## ERP 读取配置

网页和后台镜像任务按需配置以下路径，未启用的来源留空。截止时间与服务配置保持一致。

```ini
ERP_JKY_INVENTORY_FILE=/var/lib/hexu-inventory/catalog.json
ERP_JKY_SETTLEMENT_FILE=/var/lib/hexu-inventory/settlement.json
ERP_JKY_FINANCE_FILE=/var/lib/hexu-inventory/finance.json
ERP_JKY_FINANCE_LINKS_FILE=/var/lib/hexu-inventory/finance-links.json
```

后台镜像只为匹配视图截取最近 31 个自然日的结算数据。它校验财务主体，生成私有副本 settlements-month.json，内容相同不重写。销售财务单关联只保存财务单号、来源单号和作用域摘要。来源单号可能指向结算单，不能直接当成销售单号或付款凭证。续采、遮罩或校验失败时不发布新的关联记录。查看最新可用时间以快照的实际截止时间为准。

## 离线回归

```sh
python3 -B -m unittest test_jky_suite_sync test_jky_financial test_inventory_catalog test_jky_settlement test_local_jky_finance test_local_match
```

## 后台报表与验收

本次是待审查源码。GitHub 的提交不会安装、启动或重启这些服务。界面代码在 ui-preview/src 中，审查时重新构建，仓库原有 web 目录不能作为本次发布产物。

hexu-suite-reports.timer 每五分钟启动一次单独的本机进程。它不需要浏览器在线，使用私有网络命名空间，不调用上游接口。销售单号、物流及订单应收来自同一销售查询。历史文件 orders-partial.sqlite3 只读，和按修改时间滚动的 24 小时快照分开查询。正式销售采集首次升级会重新开始未完成的旧格式断点，已发布原单继续保留到完整采集成功。

1. 审查后在隔离的预发布环境构建，替换模板占位符。__RELEASE__ 指向本次完整源码，__USER__ 使用原 ERP 服务账号，__DATA_DIR__ 为 ERP_DB 所在目录。预建该目录下的 suite 目录，归该账号所有，权限 0700。该账号需要已有的只读采集组权限。
2. __ENVIRONMENT_FILE__ 只放下列非密钥配置和上文四个路径，指向采集输出。ERP_DB 应为原工作库的绝对路径。不要复制数据库、应用密钥、令牌或账号到仓库。可按需增加 ERP_AGENT_FILE、ERP_QC_DAILY_MAPPING 和相同的 ERP_REBATE_AGENT_ID。若更换账套，必须使用隔离的新目录。
3. 先用 systemd-analyze verify 校验替换后的模板，再单次运行报表服务。核查日志、首屏数据截止时间、企业归属和文件权限。核对单次采集的调用次数、已有计划与剩余额度后才启用相应计时器。采集与报表任务均需验证第二次触发。停用时先停止计时器与单次服务，保留采集原件，回滚代码后重启原服务。
4. 未授权时不要安装计时器。不要把客户账套放到 CI。下方独立测试使用合成资料。qa.suite_smoke 另需本地授权快照，单独运行。

```ini
ERP_FULL_SUITE=1
ERP_COMPACT_ONLY=1
ERP_DEMO=0
ERP_UNIFIED_ADMIN=0
ERP_DB=__DATA_DIR__/erp.sqlite3
ERP_JKY_ORDERS_FILE=/var/lib/hexu-inventory/orders.sqlite3
```

每轮分别计算订单对账、往来原单和物流首页。若配置千川日报，则另外计算品牌日耗。仅在已认证、未限制模块的管理员读取默认查询时使用私有缓存。自选时间、搜索、分页和权限受限的查询仍走原有鉴权及查询逻辑。缓存有效期 10 分钟，跨日、源文件替换、凭证过期、缓存损坏时回到原查询。历史缺失日期不补零。后台计算时间与上游同步时间分别展示。

日志的 rows 是处理范围计数，品牌按天计数，订单按单计数。ready 仅说明任务正常执行，不能证明结算凭证齐全、客户已付款、财务已审核或已开票。partial 或非零退出要检查 failed 及服务日志。未取得的来源应按未接入、资料不足或过期处理。自动审单、单价抽查等开发验收入口保持原范围。该任务不认领、不核销、不自动送审、不推送外部消息。

```sh
python3 -B -m unittest test_sales_delivery test_suite_reports test_jky_suite_sync test_local_match test_local_wms test_local_qc_reports
cd ui-preview
npm ci
npm test
npm run build
```
