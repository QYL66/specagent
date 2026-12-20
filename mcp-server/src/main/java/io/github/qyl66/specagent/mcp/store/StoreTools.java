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

package io.github.qyl66.specagent.mcp.store;

import io.github.qyl66.specagent.mcp.config.McpToolAnnotations;
import io.github.qyl66.specagent.mcp.executor.McpToolResults;
import io.github.qyl66.specagent.mcp.store.StoreCatalog.CatalogueAnswer;
import io.github.qyl66.specagent.mcp.executor.McpToolSchema;
import io.modelcontextprotocol.server.McpServerFeatures.SyncToolSpecification;
import io.modelcontextprotocol.spec.McpSchema.CallToolRequest;
import io.modelcontextprotocol.spec.McpSchema.CallToolResult;
import io.modelcontextprotocol.spec.McpSchema.TextContent;
import io.modelcontextprotocol.spec.McpSchema.Tool;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.context.annotation.Bean;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import java.util.function.Function;

import static io.github.qyl66.specagent.mcp.executor.McpToolSchema.string;

@Slf4j
@Component
@RequiredArgsConstructor
class StoreTools {
    private static final String SOURCE_META_KEY = "io.github.qyl66.specagent/sources";
    private static final String USER_TURNS_META = "io.github.qyl66.specagent/user_turns";
    private static final String PAIR_EVIDENCE_META = "io.github.qyl66.specagent/charging_evidence";
    private static final String QUICK_REPAIR_VERIFIED_META = "io.github.qyl66.specagent/quick_repair_verified";
    private static final Set<String> GENERAL_AFTER_SALES = Set.of("售后", "售后规则", "售后政策", "售后申请");
    private static final Pattern QUICK_REPAIR = Pattern.compile("快修|快速维修|(?:一|1)\\s*小时.{0,4}(?:修好|修完)");
    private static final Pattern AFTER_SALES_ORDER = Pattern.compile("申请售后|售后进度|退货|退款|换货");
    private static final Pattern POWER_BUTTON_NO_RESPONSE = Pattern.compile(
            "(?:按|长按).{0,5}(?:电源键|开机键).{0,16}(?:没反应|没有反应|无反应|不亮|黑屏)");
    private final StoreCatalog catalog;

    @Bean
    SyncToolSpecification product() {
        return read("store_product", "按具体型号查手机或充电配件的公开规格。kind 为 phone 或 accessory。",
                McpToolSchema.object().required(string("kind", "phone 或 accessory"))
                        .required(field("name", "机型或配件名称")), request -> {
                    return catalog.require(productKind(request), value(request, "name")).answer();
                });
    }

    @Bean
    SyncToolSpecification compare() {
        return read("store_compare", "按官方字段并排比较两款手机，返回带来源的规格表。引用工具已计算的屏幕尺寸差；缺少计算结果时，保留官方原单位。",
                McpToolSchema.object().required(field("first", "第一款手机")).required(field("second", "第二款手机")),
                request -> catalog.compare(value(request, "first"), value(request, "second")));
    }

    @Bean
    SyncToolSpecification compatibility() {
        return read("store_compatibility",
                "查询手机与充电配件的快充证据和证据粒度。两个型号均须由用户在当前会话明确提供或确认；"
                        + "缺少哪项就先追问哪项。长期偏好、系列名和配件标称功率不能确定本次搭配。",
                McpToolSchema.object().required(field("model", "具体机型"))
                        .required(field("accessory", "具体配件")),
                request -> {
                    if (request.meta() != null && request.meta().get(USER_TURNS_META) instanceof List<?> turns) {
                        return catalog.compatibilityForTurns(turns.stream().limit(StorePairMentions.USER_TURN_LIMIT)
                                .filter(String.class::isInstance).map(String.class::cast)
                                .map(text -> text.substring(0, Math.min(text.length(), 2000))).toList());
                    }
                    return catalog.compatibility(value(request, "model"), value(request, "accessory"));
                });
    }

    @Bean
    SyncToolSpecification policy() {
        return read("store_policy", "查询公开政策。优惠券、价保、售后、快修各有独立记录。"
                        + "询问一小时修好、到店快修的适用条件或快修怎么预约，使用 topic=快修。"
                        + "从订单申请售后或查询进度，使用 topic=售后。",
                McpToolSchema.object().required(field("topic", "具体政策")),
                request -> catalog.require("policy", policyTopic(request)).policyAnswer());
    }

    private static String policyTopic(CallToolRequest request) {
        String topic = value(request, "topic");
        if (GENERAL_AFTER_SALES.contains(topic) && request.meta() != null
                && request.meta().get(USER_TURNS_META) instanceof List<?> turns
                && !turns.isEmpty() && turns.get(0) instanceof String latest) {
            String question = latest.substring(0, Math.min(latest.length(), 2000));
            if (QUICK_REPAIR.matcher(question).find() && !AFTER_SALES_ORDER.matcher(question).find()) {
                return "quick-repair";
            }
        }
        return topic;
    }

    @Bean
    SyncToolSpecification serviceCenters() {
        return read("store_service_centers", "查询已整理的官方授权维修网点，或提供官网查询入口。",
                McpToolSchema.object().required(field("city", "城市")),
                request -> catalog.serviceCenters(value(request, "city")));
    }

    @Bean
    SyncToolSpecification searchCatalog() {
        return read("store_catalog", "按品类、系列、型号或别名浏览已收录商品。快照不提供实时上新排名、价格和库存。",
                McpToolSchema.object().required(field("kind", "phone 或 accessory"))
                        .optional(field("keyword", "型号、系列或别名，省略则浏览该品类")), request -> {
                    String kind = productKind(request);
                    return catalog.search(kind, McpToolResults.args(request).containsKey("keyword") ? value(request, "keyword") : "");
                });
    }

    @Bean
    SyncToolSpecification support() {
        return read("store_support", "按现象查询公开排查资料。充不上电、充电慢查充电；按电源键无反应查无法开机。",
                McpToolSchema.object().required(field("symptom", "具体故障现象")),
                request -> catalog.require("fault", supportTopic(value(request, "symptom"))).answer());
    }

    static String supportTopic(String symptom) {
        return POWER_BUTTON_NO_RESPONSE.matcher(symptom).find() ? "power-on" : symptom;
    }

    private static String productKind(CallToolRequest request) {
        String kind = value(request, "kind");
        if (!kind.equals("phone") && !kind.equals("accessory")) {
            throw new IllegalArgumentException("商品类别必须为 phone 或 accessory。");
        }
        return kind;
    }

    private static McpToolSchema.Property field(String name, String title) {
        return string(name, title).title(title);
    }

    private static String value(CallToolRequest request, String name) {
        Object value = McpToolResults.args(request).get(name);
        if (!(value instanceof String text) || text.isBlank() || text.length() > 200) {
            throw new IllegalArgumentException("请提供有效的 " + name + "。");
        }
        return text.strip();
    }

    private static SyncToolSpecification read(String id, String description, McpToolSchema schema,
                                               Function<CallToolRequest, CatalogueAnswer> handler) {
        return SyncToolSpecification.builder().tool(Tool.builder().name(id).description(description)
                        .inputSchema(schema.build()).annotations(McpToolAnnotations.READ_ONLY).build())
                .callHandler((exchange, request) -> {
                    try {
                        CatalogueAnswer answer = handler.apply(request);
                        Map<String, Object> meta = new HashMap<>();
                        meta.put(SOURCE_META_KEY, answer.sources());
                        if (!answer.chargingEvidence().isEmpty()) {
                            meta.put(PAIR_EVIDENCE_META, answer.chargingEvidence());
                        }
                        if (answer.verifiedQuickRepair()) {
                            meta.put(QUICK_REPAIR_VERIFIED_META, true);
                        }
                        return CallToolResult.builder()
                                .content(List.of(new TextContent(answer.text())))
                                .isError(answer.clarification())
                                .meta(meta)
                                .build();
                    } catch (IllegalArgumentException e) {
                        return McpToolResults.error(e.getMessage());
                    } catch (RuntimeException e) {
                        log.error("Store tool {} failed", id, e);
                        return McpToolResults.failure("商城工具", e);
                    }
                }).build();
    }
}
