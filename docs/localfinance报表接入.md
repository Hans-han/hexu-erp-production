# localfinance 本地报表接入

本机有两个独立入口。原「启动禾序ERP全系统演练」继续生成模拟数据。「启动禾序ERP平台报表」读取已由采集程序发布的报表，不向平台发起请求，不读取采集密钥。两个入口使用独立的临时数据库。平台报表模式不会自动取得正式 ERP 的合同、客户归属、核价和核销台账。退出服务后，本机临时录入不保留。

在本仓库的 data/platform 目录下放置下列报表，也可用 HEXU_REPORT_DIR 指向已同步的报表目录。支持把文件平铺在同一目录，或保留 hexu-agent-reports 和 hexu-inventory 子目录。同一来源只保留一份。文件由现有 ERP 采集器生成，不接受改名的 Excel 或原始接口响应。

| 业务 | 文件 | 可单独指定的路径变量 |
|---|---|---|
| 千川代理商日报 | daily.json | ERP_AGENT_FILE |
| 吉客云库存 | catalog.json | ERP_JKY_INVENTORY_FILE |
| 吉客云销售单 | orders.sqlite3 | ERP_JKY_ORDERS_FILE |
| 吉客云财务 | finance.json | ERP_JKY_FINANCE_FILE |
| 吉客云销售结算 | settlement.json | ERP_JKY_SETTLEMENT_FILE |
| 吉客云历史订单（可选） | history.sqlite3 | ERP_JKY_HISTORY_FILE |

默认要求日报和至少一份库存、销售单、财务或结算报表同时到位。可以用 ERP_REBATE_AGENT_ID 限定代理商，否则采用日报标识。请核对同一账套、覆盖期及实际采集时间。缺报不等于零，时效以各页面的同步状态为准。日报文件更新后重新打开工作台。请勿把原始密钥、令牌或生产数据库放进报表目录。

运行 `python3 -B qa/full_erp.py --reports data/platform --check` 可检查报表。准备好后双击「启动禾序ERP平台报表.command」进入本地工作台。无需替换原演练账套。
