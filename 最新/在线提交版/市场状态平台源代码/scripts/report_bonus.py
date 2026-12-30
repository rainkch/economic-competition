"""Bonus evidence. Derive headline figures from the same raw summaries as the main report."""
from build_product_report import (page,grid,tile,shot,tbl,slab,panel,flow,graph,note,
    D,Q,T,VER,JM,BT,WS,SHELL,statistics,DOCS,LOCAL_RUN)

GROUPS=[("stdref","httptools · 基线"),("standard","httptools · 新版"),
        ("reference","h11 · 基线"),("final","h11 · 新版")]
PERF="01　性能优化报告"
LOAD="02　JMeter 压力测试报告"
ADR="03　架构决策记录"
MON="04　监控仪表盘"
std=JM["standard"]
base=JM["stdref"]
a,b=BT["stdref"],BT["standard"]
delta=(1-b["median_p95"]/a["median_p95"])*100


def bonus():
    pages=[]
    add=pages.append
    m=LOCAL_RUN["monitor"]
    add(page(PERF,"网关改动后，热点查询的尾部延迟下降",
        "12 月 27 日早先的对照固定主机、样本、业务服务、限流额度及解析器，只替换网关模块。修订后复测见第 3、9、10 页。",
        grid(tile(f'{delta:.2f}%',"同步负载下的 P95 降幅","五轮的中位数 · httptools"),
             tile(f'{base["all"]["p95"]} → {std["all"]["p95"]} ms',"JMeter 整体 P95","每组 12,000 次分散请求"),
             tile(f'{std["rps"]:.2f} 次/秒',"新版实测吞吐","与基线相差 +%.2f 次/秒"%(std["rps"]-base["rps"])),cls="three")+
        '<h2 class="mt">优化位置与代价</h2>'+
        tbl(["观察","处理","代价与保护"],[
            ["相同看板请求反复进入业务层","公开只读 JSON 响应复用 2 秒，上限 96 项","允许短时滞后。鉴权、预警写入和错误响应不复用。"],
            ["同一时刻多次回源","同进程合并同时到达的相同查询","首请求完成后唤醒等待者。失败不成为有效缓存。"],
            ["上游偶发长等待","限定等待并标记历史快照年龄","无可用历史时返回 503。历史响应附 no-store。"],
            ["诊断数据与首屏竞争","保留轻量首页视图，诊断全文按需读取","压测仍走完整诊断接口，防止用缩小的响应替代。"],
        ],"compact")+
        note("两组都设置 200 ms 间隔，吞吐受客户端节奏限制。上述结果能说明相同负载下的延迟变化，不能据此估算最大容量。"),
        "性能优化　/　基线网关 76c9c04 · 新版 "+VER+" · services/api_gateway/snapshot_cache.py"))

    vals=lambda k:[r["p95"] for r in BT[k]["rounds"]]
    add(page(PERF,"同步突发时，逐轮比较客户端 P95",
        "120 个客户端预热后等待同一个起跑信号，每 200 ms 发起一波请求，共 25 波。每轮 3,000 次，基线与新版各测五轮。",
        graph(["第 1 轮","第 2 轮","第 3 轮","第 4 轮","第 5 轮"],
              [vals("standard"),vals("stdref")],["新版　毫秒","基线　毫秒"],height=218,low=0,high=60,limit=50)+
        '<p class="mini sm">上图使用 httptools。虚线是 50 ms 参考值。下表同时保留纯 Python 解析器 h11 的对照。</p>'+
        '<div class="sm">'+tbl(["网关组","第 1 轮","第 2 轮","第 3 轮","第 4 轮","第 5 轮","中位数","通过轮数"],
            [[label,*[f'{p:.2f}' for p in vals(k)],f'{BT[k]["median_p95"]:.2f}',str(BT[k]["passed_rounds"])+" / 5"] for k,label in GROUPS],"num tiny",mark=[1],warn=[3])+'</div>'+
        note(f'新版 httptools 共 {b["under_50"]:,} / {b["total"]:,} 次小于 50 ms。h11 新版首轮 P95 达 81.56 ms，仍有超标。通过要求总体及各端点 P95 均低于 50 ms，预热和实测请求均成功。',True),
        "性能优化　/　scripts/load_test.py · evidence 下 20 份逐轮 JSON · 中位数按轮计算，未合并所有请求重新排序"))

    add(page(PERF,"流吞吐、浏览器推送和首屏分别计时",
        "三个实验的测量起点、终点和环境不同。历史集群记录用于说明工程优化路径。右下为修订后的工作台首屏。",
        '<h2>历史集群记录　·　2026 年 12 月 25 日　·　单位为条 / 秒</h2>'+
        tbl(["合成输入","原实现","调整后依次运行","热态再次运行"],[
            ["150,000 条","63,375","141,380","163,144"],
            ["300,000 条","117,526","186,575","203,745"],
            ["1,000,000 条","119,802","195,095","236,701"],
        ],"num compact")+
        '<p class="sub sm">Kafka → Flink 1.19 → Kafka，4 分区、并行度 4，32 个同日合成键，预热 2,000 条。从发送至收到全批匹配输出计时。优化涉及流式解析、按键分区、LZ4 及编译参数。只有首批紧接重启，不含容器启动时间。</p>'+
        grid(panel("早先的推送实验　·　单连接",f'在隔离库里顺序发起 {WS["validated_messages"]} 次授权 HTTP 写入，逐条匹配 WebSocket 业务消息。P50 为 {WS["p50_ms"]:.2f} ms，P95 为 {WS["p95_ms"]:.2f} ms，峰值 {WS["max_ms"]:.2f} ms。剔除握手与心跳，不经过 Kafka 和 Flink。',"panel"),
             panel("修订后首屏　·　1920 × 1080","五个独立浏览器上下文依次测得 "+'、'.join(f'{v:.1f}' for v in LOCAL_RUN["first"])+f' ms。中位数为 {LOCAL_RUN["first_median"]:.1f} ms。从开始导航到出现状态名与配置权重，不含启动后端或等待所有图表。',"panel"),cls="mt")+
        note("集群的短批消息吞吐不能换算成单个浏览器每秒可收到的推送量。新版集群长时间稳定性与故障恢复仍待复测。",True),
        "性能优化　/　evidence/20261225 · websocket.json · 20261227-local/shell-check.json"))

    add(page(LOAD,"分散访问采用 120 个活跃用户和完整诊断响应",
        "JMeter 5.6.3 非图形模式。Windows 11 AMD64，Ryzen 7 9800X3D，16 个逻辑处理器，系统可用总内存约 31.7 GiB。",
        flow("负载",("2 秒升至 120 用户","每次请求前等待 200 ms"),("每用户执行 20 轮","一轮顺序访问五个接口"),("共 12,000 次请求","客户端与服务端在同一主机"))+
        flow("服务",("Python 3.14.6","Uvicorn 0.54.0 单进程"),("本机 SQLite 副本","两个网关均为每分钟 36,000 次"),("两组解析器","httptools 0.9.0 及 h11 分开对比"))+
        '<h2 class="mt">怎样判定一次请求成功</h2>'+
        tbl(["请求","响应特征","请求","响应特征"],[
            ["GET　regimes/current","regime_label","GET　data/overview","asset_price_rows"],
            ["GET　data/assets","asset_code","GET　features/diagnostics","quadrant"],
            ["POST　/graphql","currentRegime","REST 路径前缀","/api/v1/"],
        ],"compact")+
        note("启用长连接和 gzip。要求 HTTP 200 且对应内容断言成功。分位数对所有样本按耗时升序排列，取向上取整的秩次。吞吐量为请求数除以首个请求发起到最后一个请求完成的秒数。")+
        '<p class="mini sm">这是受控的短时访问。活跃线程数与同一瞬间在服务端执行的查询数不同。内容断言检查响应结构，数值正确性另由测试覆盖。</p>',
        "压力测试　/　scripts/dashboard.jmx · scripts/summarize_benchmarks.py · evidence/benchmark-summary.json"))

    by_group=[]
    for k,label in GROUPS:
        r=JM[k]["all"]
        by_group.append([label,f'{JM[k]["duration_s"]:.3f}',f'{JM[k]["rps"]:.2f}',r['p50'],r['p95'],r['p99'],r['max'],r['failed'],f'{r["under_50"]:,}'])
    detail=[]
    for k in ("regimes/current","data/overview","data/assets","features/diagnostics","graphql"):
        r=std[k]
        detail.append([k,f'{r["requests"]:,}',r['p50'],r['p95'],r['p99'],r['max'],r['failed'],r["requests"]-r["under_50"]])
    add(page(LOAD,"完整接口五项均通过内容断言",
        "每行对应一次独立的完整 JMeter 运行。P50、P95、P99 和最长耗时以毫秒计。最后一列给出严格小于 50 ms 的请求数。",
        tbl(["网关组","耗时 / 秒","次 / 秒","P50","P95","P99","最长","失败","低于 50"],by_group,"num tiny",mark=[1])+
        '<h2 class="mt">新版 httptools 逐接口结果</h2>'+
        tbl(["接口","请求","P50","P95","P99","最长","失败","≥ 50 ms"],detail,"num tiny",warn=[1])+
        note("7 次用时达到或超过 50 ms，全部来自数据概览。对应本次请求总数的 0.058%。整体 P95 低于目标也不代表逐次都能满足。",True),
        "压力测试　/　evidence 中 stdref、standard、reference 与 final 的 .jtl.gz 原始结果 · 四组各 12,000 次"))

    add(page(LOAD,"复测时保留失败批次，区分本机与分布式入口",
        "在独立进程或测试卷执行。关闭真实外部通知，记录服务版本与限流配置。每组单独计时，避免前一组耗尽下一组的配额。",
        grid(slab("01　先核对端口","本机 8765 配合独立 SQLite 副本。分布式版 3100 经 Nginx。二者分别归档。日常本机限额为每分钟 6,000，压测须单独设置 36,000。")+
             slab("02　按固定参数重跑","在空结果目录保存 JTL。保持 JMX 中默认线程数、20 轮循环、断言和 200 ms 等待。同步测试另按五轮执行，不与 JMeter 同时运行。")+
             slab("03　检查误差来源","先看失败、429 和 5xx，再分析各端点 P95、P99 及最大值。保留原始 JTL、启动参数、CPU 与内存状况。不要删除较慢轮次。"),
             panel("旧镜像运行记录","12 月 27 日旧部署的 3100 入口在首个完整汇总窗口内记录 720 次请求、200 次失败，占 27.78%。负载过高后终止。此记录只反映未完成的旧版实验。","panel")+
             note("当前环境无法通过 Docker 管理管道重建部署。新版仅完成 Compose 配置检查及本机实测。正式录制前在独立项目名和空卷复验新版，再更新集群结论。",True))+
        '<pre>jmeter -n -t scripts/dashboard.jmx -Jhost=127.0.0.1 -Jport=8765 -Jloops=20 -l run01.jtl\npython scripts/summarize_benchmarks.py run01.jtl\npython scripts/load_test.py --url http://127.0.0.1:8765 --users 120 --rounds 25 --interval-ms 200 --output burst01.json</pre>',
        "压力测试　/　命令假定 JMeter 已加入 PATH，且当前目录为项目根目录 · evidence/old-docker-incomplete.txt"))

    add(page(ADR,"ADR-007 / 008　估值、交易和信号沿用不同日历",
        "状态为已采用。此前限制前向填充的做法误删了长假后的第一笔收益。首页当前配置也不能还原历史上逐日变化的权重。",
        grid(slab("007　为何保留项目日","删除所有非共同报价日会丢掉单边开市日的资产变化。保留项目轴，按前次有效收盘计价，交易另用五项原始报价与工作日的交集。")+
             slab("代价与验收","债券为久期近似，休市估值依赖旧价。逐笔核对修复的 18 条变动，保留自然日年化，回归测试覆盖休市与恢复报价。"),
             slab("008　为何分成两种试算","只将当前权重覆盖到历史某种状态会混入今天的信息。保留这种操作作为固定情景。动态回放使用逐日状态与风险分，收盘确定后下一期生效。")+
             slab("代价与验收","动态回放从 2022 年开始，持仓随报价漂移。核对两模型各四行五列权重、手续费敏感性、基准成本与起始净值。"))+
        '<div class="mt">'+flow("调仓顺序",("当期","按上一期持仓计算收益"),("收盘","检查五项报价与合格信号"),("下期","应用新权重，计入换手费用"))+'</div>'+
        note("回退路径为恢复升级前的完整数据库副本和配套代码。仅回退前端会使权重、样本和计算版本不一致。"),
        "决策记录　/　pipeline/portfolio.py · services/feature_service/main.py · tests/test_portfolio_regression.py"))

    add(page(ADR,"ADR-009 / 010　如何避免混用旧数据与新的模型结果",
        "状态为已采用，本机验证通过。分布式部署需要分别测试复用卷和空卷，检查不同存储的版本及条数。",
        grid(panel("009　公开响应的复用边界","只允许指定 GET 和少量只读 GraphQL。缓存键包含参数、响应协商信息和请求体。鉴权、Cookie、条件请求、个性化内容、写入及错误均绕过。入口仍执行限流和计时。","panel"),
             panel("010　仓库升级与版本标识","复用数据卷可以节省导入时间，但可能保留旧标签。优先保留业务记录并更新派生结果。记录数据来源、模型版本与截止日，启动及监控页检查一致性。","panel"))+
        '<h2 class="mt">替代方案、运行代价与检查</h2>'+
        tbl(["决策","未选方案","需要承担的代价","验收与处置"],[
            ["009","所有接口共用长缓存","短缓存仅减少重复热点读取","检查身份隔离、错误重试及过期标记。"],
            ["009","上游超时仍无限等待","历史值最长保留 300 秒","返回快照年龄。超期或无快照时显示不可用。"],
            ["010","每次覆盖完整仓库","保留历史配置需要额外迁移步骤","对照账户、规则和事件，检查模型末日。"],
            ["010","只检查数据文件是否存在","跨库镜像可能出现半完成状态","核对状态数、信号数和版本，异常先停演示。"],
        ],"compact")+
        note("ADR-001 至 006 记录存储、导入、切分、凭据、双模型及读写分流。新增 011 说明日历时效，012 说明外部资讯断网处理。详见 docs/ADR.md。"),
        "决策记录　/　tests/test_snapshot_responses.py · tests/test_release_upgrade.py · /api/v1/system/release"))

    add(page(MON,"运行监控原图　·　本机压力测试后的进程状态",
        f'{m["captured"]} 采集。当前网关已返回 {m["requests"]} 次 HTTP 响应。图表显示最近 512 个核心 REST 请求的服务端耗时。',
        '<figure class="mid">'+shot("monitoring").replace('<figure>','').replace('</figure>','')+'</figure>'+
        f'<p class="mini sm">窗口 P95 为 {m["p95"]}，{m["range"]}。图中包含压测后的页面访问，计时止于响应头发出。JMeter 按客户端全程计时。</p>',
        "监控证据　/　docs/screenshots/monitoring.png · 原图 1920 × 1080 · 入口为数据质量与血缘审计中的查看运行监控"))

    add(page(MON,"截取监控证据时，保留时间、样本和运行模式",
        "监控页可见时每 5 秒刷新。先核对网关与仓库版本，再检查延迟、限流和错误。当前截图只代表这一个进程。",
        tbl(["读数","本次观察","解释与异常排查"],[
            ["运行来源","本机 SQLite · 版本一致","分布式模式还要检查中间件、初始化任务和 Flink 作业状态。"],
            ["仓库与模型","6,552 状态日 · 1,581 信号日","末日为 2026-04-30。若版本不符，暂停演示，核对仓库来源。"],
            ["响应缓存",f'{m["hitCount"].replace(" 次命中","").replace(" 次查询","")} · {m["hits"]}',"分母只包含参与查询的请求。命中率不代表数据完整率。"],
            ["错误与限流","5xx 为 0 · 429 为 0","按当前进程累积。出现异常先看错误率、配额和超时回退。"],
            ["实时链路","1 个连接 · 0 条事件","本实例未发送模拟行情。300 次推送在另一隔离进程验证。"],
        ],"compact")+
        grid(panel("如何复现截图","打开第 6 页，点击“查看运行监控”。在原标签访问其他功能后返回。确认采集时间已更新，暂停刷新，保存完整窗口，然后继续刷新。","panel"),
             panel("业务侧也要看样本量","打开第 5 页底部的历史命中率。样本外 GMM 避险命中为 0 / 14，来自两段连续信号。与运行监控一起展示，区分系统健康和策略有效性。","panel"),cls="mt")+
        note(f'修订后复测　·　120 用户，五轮合计 {LOCAL_RUN["total"]:,} 次，{LOCAL_RUN["under"]:,} 次低于 50 ms。各轮客户端 P95 的中位数为 {LOCAL_RUN["median"]:.2f} ms。首屏可读耗时中位数为 {LOCAL_RUN["first_median"]:.1f} ms。'),
        "监控证据　/　evidence/20261227-local/ 下的 burst1–5.json、monitoring-readings.json、shell-check.json"))
    return pages
