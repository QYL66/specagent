-- Read-only Xiaomi catalogue and starter questions. Preserve admin edits on repeated setup.
INSERT INTO t_intent_node (id, intent_code, name, level, description, mcp_tool_id, require_confirm, kind, sort_order, enabled) VALUES
    ('2001523723396310101', 'store_date', '今天日期', 0, '查询日期', 'current_date', 0, 2, 10, 1),
    ('2001523723396310102', 'store_product', '商品规格', 0, '查手机或充电配件的公开规格', 'store_product', 0, 2, 20, 1),
    ('2001523723396310103', 'store_compare', '机型规格对比', 0, '并排比较两款手机并标注出处', 'store_compare', 0, 2, 30, 1),
    ('2001523723396310104', 'store_compatibility', '充电配件兼容', 0, '根据手机和配件查找快充证据', 'store_compatibility', 0, 2, 40, 1),
    ('2001523723396310105', 'store_policy', '促销与售后规则', 0, '查阅优惠券、价保和售后规则', 'store_policy', 0, 2, 50, 1),
    ('2001523723396310106', 'store_service_centers', '官方授权维修网点', 0, '查找官方授权维修网点', 'store_service_centers', 0, 2, 60, 1),
    ('2001523723396310110', 'store_catalog', '浏览商城商品', 0, '按系列、名称和别名浏览目录快照', 'store_catalog', 0, 2, 70, 1),
    ('2001523723396310111', 'store_support', '故障资料', 0, '查阅手机充电故障的公开排查资料', 'store_support', 0, 2, 80, 1)
ON CONFLICT DO NOTHING;

-- Keep read-only tools available. These manuals guide when and how to call them.
INSERT INTO t_agent_skill (id, skill_code, name, description, content, sort_order) VALUES
    ('2001523723396310301', 'store_charging_compatibility', '快充兼容核对',
     '用户想知道某款手机搭配某个充电器、充电宝或线材能否快充、能跑多少瓦，或正在追问这组搭配。',
     $skill$
# 快充兼容核对

1. 确认本次搭配中的具体手机和配件型号。可沿用当前会话中用户已确认的型号。缺哪项就问哪项，两项都缺时一次问清。长期偏好、系列名、标称功率和接口类型都不足以确定具体型号。
2. 两项确定后，用手机型号和配件型号分别填写 store_compatibility 的 model 与 accessory。工具返回多个候选时，列出足以区分的候选项并请用户确认。
3. 回答时分别说明手机侧支持的协议、配件端口标称输出和这组搭配的证据。只有具体配对证据才可以报告该配对的已知功率，并注明测试条件。系列范围、配件单口或多口合计功率都不能推断成这台手机的实际功率。
4. 缺少具体配对证据时，明确写出“这组搭配的实际协商功率待确认”。引用工具返回的手机和配件官方链接，并让读者看得出哪条链接支持哪项信息。
$skill$, 10),
    ('2001523723396310302', 'store_charging_troubleshooting', '充电故障排查',
     '用户反馈手机无法充电、充电慢或充电断续，希望排查或在尝试后询问下一步。',
     $skill$
# 充电故障排查

1. 用用户描述区分无法充电、充电慢和充电断续，结合本会话中已经尝试的线材、充电器及结果。只有现象模糊到无法选资料时才追问，如“完全没有充电提示，还是有提示但充得慢？”。
2. 先按已知现象用 store_support 查询官方排查资料。资料不足时补查知识库。根据已有尝试给出资料支持的下一步，避免让用户重复已确认无效的操作。
3. 说明观察到什么现象时可以继续排查，何时应联系官方售后。用户明确报告进液、电池鼓包、焦味或异常发热时，停止常规充电测试并联系官方售后。
4. 给出所用官方资料链接。用户要查授权网点时，已有城市就调用 store_service_centers；城市未知时提供官方入口，或询问城市。目录未收录只说明当前缺记录。
$skill$, 20)
ON CONFLICT DO NOTHING;

INSERT INTO t_sample_question (id, title, description, question) VALUES
    ('2001523723396310201', '商品咨询', '查阅官方规格', 'REDMI K90 的有线充电功率和快充协议是什么？'),
    ('2001523723396310202', '规格比对', '区分同系列机型', '对比 REDMI K90 和 REDMI K90 Pro Max 的屏幕、电池和充电规格。'),
    ('2001523723396310203', '促销政策', '解释优惠适用范围', '小米商城的优惠券能叠加吗？'),
    ('2001523723396310204', '售后咨询', '查阅官方排查资料', 'REDMI K90 换了线还是充不上电，可以先排查什么？')
ON CONFLICT (id) DO NOTHING;
