/*
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements.  See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 *
 * Modified for SpecAgent.
 */

package io.github.qyl66.specagent.agent.tool;

import java.text.Normalizer;
import java.util.List;
import java.util.regex.Pattern;

/** Guarded storefront turns keep model answer tokens off SSE until a grounded answer is selected. */
public enum StorefrontAnswerPolicy {
    STANDARD, PAIRING, CHARGING_HAZARD, AMBIGUOUS_TRIM, QUICK_REPAIR, REPAIR_AND_LABEL_POWER, ACCESSORY_CABLE_GUIDE;

    public static final String USER_TURNS_META = "io.github.qyl66.specagent/user_turns";
    public static final String PAIRING_TOOL = "store_compatibility";
    public static final String POLICY_TOOL = "store_policy";
    public static final String PAIR_EVIDENCE_META = "io.github.qyl66.specagent/charging_evidence";
    public static final String QUICK_REPAIR_VERIFIED_META = "io.github.qyl66.specagent/quick_repair_verified";
    public static final String QUICK_REPAIR_URL = "https://www.mi.com/service/quick-repair";
    private static final Pattern QUICK_REPAIR_REQUEST = Pattern.compile("快修|快速维修|(?:一|1)\\s*小时.{0,4}(?:修好|修完)");
    private static final Pattern OTHER_POLICY = Pattern.compile(
            "售后进度|申请售后|退货|退款|换货|价保|优惠券|演示|本项目|(?:不是|不问|不用|不要|不查)(?:问|查|说)?(?:的是)?快修");
    private static final Pattern REPAIR_ENTRY = Pattern.compile(
            "(?:到店维修|到店快修|快修|授权维修|维修网点).{0,10}(?:查询|入口|官网|预约|在哪|怎么查|怎么约)"
                    + "|(?:查询|官方|预约).{0,10}(?:到店维修|到店快修|快修|授权维修|维修网点).{0,8}(?:入口|官网|预约|查询)");
    private static final Pattern REPAIR_AVAILABILITY = Pattern.compile(
            "(?:改期|预约|可约|号源).{0,36}(?:服务点|维修点|门店|网点).{0,12}(?:接单|可约|有号)"
                    + "|(?:服务点|维修点|门店|网点).{0,16}(?:可约时段|能接单|接单情况)");
    private static final Pattern LABEL_POWER = Pattern.compile(
            "(?:标签|铭牌|包装|标称).{0,24}(?:实际(?:充电|协商)?(?:功率|瓦数)|协商功率)"
                    + "|(?:实际(?:充电|协商)?(?:功率|瓦数)|协商功率).{0,24}(?:标签|铭牌|包装|标称)");
    private static final Pattern NOT_REPAIR = Pattern.compile(
            "(?:不问|不查|不需要|不用|不要).{0,3}(?:快修|到店维修|授权维修|维修入口|维修网点)");
    private static final Pattern CHARGING = Pattern.compile("充|功率|配件|瓦|\\d\\s*w(?![a-z])|换(?:了.{0,3})?线|插线|适配器|换头|pb\\d|plm\\d|usb", Pattern.CASE_INSENSITIVE);
    private static final Pattern HAZARD = Pattern.compile("(?:又|明显|异常|严重|很)?(?:发烫|过热|异常发热|烫手)|鼓包|焦味|冒烟");
    private static final Pattern NEGATIVE_HAZARD = Pattern.compile("(?:没有|并无|无|不)(?:明显|异常)?(?:发热|发烫|过热|烫手|鼓包|焦味|冒烟)");
    private static final Pattern PAIR = Pattern.compile("兼容|搭配|适配|实测|协商|配.{0,18}(?:充|能|跑|满|功率)|用.{0,16}(?:能|给|跑|满)|能(?:否|不能|跑|到|满)|跑.{0,4}(?:瓦|w|满|速)|满速|给.{0,16}充", Pattern.CASE_INSENSITIVE);
    private static final Pattern OUTPUT_TARGET = Pattern.compile(
            "充(?:电)?到\\s*(?:\\d+(?:\\.\\d+)?\\s*(?:w(?![a-z])|瓦|(?=吗|么|[？?]|$))|多少\\s*(?:w(?![a-z])|瓦))"
                    + "|(?:能|可以).{0,8}满\\s*\\d+|吃(?:多少|多大)功率",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern ACTUAL_CHARGE_REQUEST = Pattern.compile(
            "(?:判断|确认|核对|查|看).{0,8}实际(?:充电|协商)?(?:速度|功率|瓦数)");
    private static final Pattern UNIDENTIFIED_ACCESSORY = Pattern.compile(
            "(?:配件|充电套装|充电器|无线充).{0,24}(?:无其他信息|信息不全|没(?:有|找到)(?:其他信息|具体型号|具体商品页|完整品名))");
    private static final Pattern KNOWN_PHONE_CONTEXT = Pattern.compile(
            "确认.{0,5}手机|手机(?:型号|机型|已知)|手机.{0,5}(?:是|用)|小米|红米|xiaomi|redmi", Pattern.CASE_INSENSITIVE);
    private static final Pattern CABLE_FIELD_REQUEST = Pattern.compile(
            "(?:哪些|什么|哪几项|这几项).{0,4}(?:字段|规格|参数)|(?:字段|规格|参数).{0,6}(?:怎么看|怎么查)");
    private static final Pattern CABLE_FIELD_ONLY = Pattern.compile(
            "只(?:想|需要)?(?:比(?:较)?|看|查|关心)|不(?:配|搭配|考虑|涉及|用).{0,5}手机|无需.{0,5}手机");
    private static final Pattern POWER_ACCESSORY = Pattern.compile(
            "充电宝|充电器|车充|无线(?:快)?充|适配器|\\d+\\s*(?:w|瓦)\\s*套装", Pattern.CASE_INSENSITIVE);
    private static final Pattern PAIRING_TOPIC = Pattern.compile(
            "功率|多少瓦|瓦数|\\d\\s*(?:w(?![a-z])|瓦)|满速|满(?:多少|多大)|快充|兼容|搭配|适配|协商|实测|充得快|给.{0,16}充",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern PAIRING_FOLLOWUP = Pattern.compile(
            "型号|机型|配件|充电器|充电宝|自带线|车充|无线充|小米|红米|xiaomi|redmi|\\d+\\s*(?:w|瓦)\\s*套装|"
                    + "(?<![a-z0-9])(?:k|pb|plm)\\s*\\d+|(?<![a-z0-9])\\d{2}\\s*(?:u|ultra|pro)(?![a-z])",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern HISTORICAL_PAIR_FOLLOWUP = Pattern.compile(
            "(?:还是|仍用|改回|换回|恢复为?|用回|回到|沿用)(?:是|用)?(?:第[一1](?:轮|次)|最初|一开始|起初|开头)");
    private static final Pattern EXPLICIT_PAIR_CARRY = Pattern.compile(
            "(?:配件|充电宝|充电器)(?:这边|方面)?(?:还是|仍是|仍用|沿用|继续用|继续使用)(?:上一[轮次]|前一轮|之前|前面|刚才|原先)");
    private static final Pattern CHARGING_INQUIRY = Pattern.compile("快充(?:咨询|核对|搭配|组合|方案)");
    private static final Pattern CONVERSATION_RECAP = Pattern.compile(
            "^\\s*(?:请\\s*)?(?:只|仅)(?:回顾|总结|根据|基于)(?:本次|这次|当前|本轮|这段|这一轮)(?:会话|对话|聊天|交流)");
    private static final Pattern FRESH_LOOKUP = Pattern.compile("(?:重新|另行|现在|再帮我|再|顺便).{0,5}(?:查|核对|核验|实测)");
    private static final Pattern ACCESSORY_MENTION = Pattern.compile(
            "(?<![a-z0-9])(?:pb|plm)\\s*\\d{2,}[a-z]*(?![a-z0-9])|(?:两万|2\\s*万|20000)\\s*(?:mah\\s*)?165\\s*(?:w(?![a-z])|瓦)",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern PHONE_MENTION = Pattern.compile(
            "(?:小米|红米|xiaomi|redmi)\\s*(?:k\\s*)?\\d{1,3}(?:\\s*(?:pro(?:\\s*max)?+|ultra|max|标准版|普通款))?+"
                    + "(?![a-z0-9]|\\s*(?:系列|全系|顶配))", Pattern.CASE_INSENSITIVE);

    public static StorefrontAnswerPolicy detect(List<String> newestFirst) {
        if (newestFirst.isEmpty()) {
            return STANDARD;
        }
        String latest = normalize(newestFirst.get(0));
        if ((CHARGING.matcher(latest).find() || latest.contains("手机"))
                && HAZARD.matcher(NEGATIVE_HAZARD.matcher(latest).replaceAll("")).find()) {
            return CHARGING_HAZARD;
        }
        boolean repairEntry = (REPAIR_ENTRY.matcher(latest).find() || REPAIR_AVAILABILITY.matcher(latest).find())
                && !NOT_REPAIR.matcher(latest).find();
        if (repairEntry && LABEL_POWER.matcher(latest).find() && !OTHER_POLICY.matcher(latest).find()) {
            return REPAIR_AND_LABEL_POWER;
        }
        if ((repairEntry || QUICK_REPAIR_REQUEST.matcher(latest).find()) && !OTHER_POLICY.matcher(latest).find()) {
            return QUICK_REPAIR;
        }
        if (latest.contains("顶配") && latest.matches(".*(?:比较|对比|各|和|与).*")
                && !latest.matches("(?i).*(?:pro|ultra|max|存储配置|最高存储|[0-9]+\\s*[gt]b).*")) {
            return AMBIGUOUS_TRIM;
        }
        if (isConversationRecap(latest)) {
            return STANDARD;
        }
        if (latest.contains("充电宝") && latest.contains("自带线") && CABLE_FIELD_REQUEST.matcher(latest).find()
                && CABLE_FIELD_ONLY.matcher(latest).find() && !ACTUAL_CHARGE_REQUEST.matcher(latest).find()) {
            return ACCESSORY_CABLE_GUIDE;
        }
        if (pairing(latest) || historicalPairFollowup(latest, newestFirst) || (latest.length() <= 40 && newestFirst.size() > 1
                && PAIRING_FOLLOWUP.matcher(latest).find()
                && !latest.matches(".*(?:换个问题|换一组|上一组不算|另外|再问|价格|库存|哪个好|屏幕|相机|优惠|售后|订单).*")
                && pairing(normalize(newestFirst.get(1))))) {
            return PAIRING;
        }
        return STANDARD;
    }

    private static boolean historicalPairFollowup(String latest, List<String> turns) {
        if (OTHER_POLICY.matcher(latest).find()
                || !HISTORICAL_PAIR_FOLLOWUP.matcher(latest).find() && !EXPLICIT_PAIR_CARRY.matcher(latest).find()) {
            return false;
        }
        return turns.stream().skip(1).limit(2).map(StorefrontAnswerPolicy::normalize)
                .anyMatch(turn -> pairing(turn) || CHARGING_INQUIRY.matcher(turn).find());
    }

    private static boolean pairing(String value) {
        return CHARGING.matcher(value).find() && (PAIR.matcher(value).find() && PAIRING_TOPIC.matcher(value).find()
                || POWER_ACCESSORY.matcher(value).find()
                        && (OUTPUT_TARGET.matcher(value).find() || ACTUAL_CHARGE_REQUEST.matcher(value).find())
                || UNIDENTIFIED_ACCESSORY.matcher(value).find() && KNOWN_PHONE_CONTEXT.matcher(value).find());
    }

    public static boolean isConversationRecap(String text) {
        return CONVERSATION_RECAP.matcher(text).find() && !FRESH_LOOKUP.matcher(text).find();
    }

    private static String normalize(String value) {
        return Normalizer.normalize(value, Normalizer.Form.NFKC);
    }

    public StorefrontAnswerPolicy evidencePolicy() {
        return this == REPAIR_AND_LABEL_POWER ? QUICK_REPAIR : this;
    }

    public String safeAnswer(String verified, String modelText, String latestUserTurn) {
        if (this == CHARGING_HAZARD) {
            return "请停止给手机充电，联系小米官方售后或授权维修中心检测。";
        }
        if (this == AMBIGUOUS_TRIM) {
            return "你说的「顶配」是指同一机型的高存储配置，还是该系列定位更高的另一款手机？请确认具体型号，我再比较。";
        }
        if (evidencePolicy() == QUICK_REPAIR) {
            String repair = verified == null
                    ? "本次未取得可核对的快修规则。请在[小米官方快修入口](" + QUICK_REPAIR_URL + ")核验适用条件和可约时段。"
                    : verified;
            if (this == REPAIR_AND_LABEL_POWER) {
                return "**到店维修**\n\n" + repair
                        + "\n\n**实际充电功率**\n\n仅凭配件标签不能确认实际协商功率。"
                        + "还需核对具体手机和配件、协议、线材及端口使用条件，并查该组合的官方配对数据或实测结果。";
            }
            return repair;
        }
        if (this == ACCESSORY_CABLE_GUIDE) {
            return "判断充电宝是否自带线，请核对官方商品规格或结构图中有无一体式或可收纳线，"
                    + "并查看包装清单，区分机身自带线和盒内另附的线。若已标明自带线，再看线的接头类型。"
                    + "请提供两款充电宝的完整品名或型号，也可在[小米商城](https://www.mi.com/shop)打开各自的官方商品页核对。";
        }
        if (verified != null) {
            return verified;
        }
        String latest = latestUserTurn == null ? "" : normalize(latestUserTurn);
        boolean phoneMentioned = PHONE_MENTION.matcher(latest).find();
        boolean accessoryMentioned = ACCESSORY_MENTION.matcher(latest).find();
        if (phoneMentioned != accessoryMentioned) {
            return clarification(accessoryMentioned);
        }
        if (phoneMentioned) {
            return "暂未取得这组搭配的可核对证据。具体机型的实际协商功率待核实，请以官方规格或实测结果为准。";
        }
        if (modelText != null && modelText.length() <= 160 && modelText.matches("(?s).*[？?]\\s*$")) {
            boolean phone = modelText.matches("(?s).*(?:手机|机型).*(?:型号|哪[款个台]).*");
            boolean accessory = modelText.matches("(?s).*(?:配件|充电宝|充电器|车充|无线充).*(?:型号|哪[款个]).*");
            if (phone != accessory) {
                return clarification(phone);
            }
        }
        return "暂未取得可核对的配对证据。请提供手机设置里显示的具体型号，及充电配件铭牌上的型号或包装完整品名。"
                + "标称功率和接口类型只能缩小范围。";
    }

    private static String clarification(boolean needsPhone) {
        return needsPhone ? "请确认本次要核对的手机具体型号，可在系统设置的设备信息中查看。"
                : "请确认本次要核对的充电配件具体型号，可查看机身铭牌、包装完整品名或官方商品页。"
                        + "标称功率和接口类型只能缩小范围。";
    }
}
