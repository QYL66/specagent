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

import com.fasterxml.jackson.databind.ObjectMapper;
import io.agentscope.core.tool.mcp.McpClientBuilder;
import io.github.qyl66.specagent.mcp.config.McpAccessConfiguration;
import io.github.qyl66.specagent.mcp.config.McpServerConfig;
import io.github.qyl66.specagent.mcp.store.StoreCatalog.Entry;
import io.modelcontextprotocol.spec.McpSchema.TextContent;
import org.junit.jupiter.api.Test;
import org.springframework.boot.SpringBootConfiguration;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.jdbc.autoconfigure.DataSourceAutoConfiguration;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;

import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.spy;

@SpringBootTest(classes = StoreSourcesHttpTest.Application.class,
        webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {"server.address=127.0.0.1", "specagent.mcp-token=mcp-test-token"})
class StoreSourcesHttpTest {
    @LocalServerPort
    private int port;

    @Test
    void resolvesDistinctiveChargingNamesFromThePublishedCatalogue() throws Exception {
        var snapshot = new ObjectMapper().readTree(Path.of("../resources/store-catalog/records.json").toFile());
        List<Entry> phones = new ArrayList<>();
        List<Entry> accessories = new ArrayList<>();
        for (var record : snapshot) {
            String kind = record.path("kind").asText();
            var entry = new Entry(record.path("id").asText(), kind, record.path("name").asText(),
                    record.path("series").asText(), record.path("source_url").asText(),
                    record.path("checked_on").asText(), record.path("details"));
            if ("phone".equals(kind)) {
                phones.add(entry);
            } else if ("accessory".equals(kind)) {
                accessories.add(entry);
            }
        }
        var catalogue = spy(new StoreCatalog(null));
        doReturn(phones).when(catalogue).entries("phone");
        doReturn(accessories).when(catalogue).entries("accessory");

        assertThat(catalogue.compatibilityForTurns(List.of("红米Turbo 5常用，20000 自带线 67 瓦的充电宝能满速吗？")).text())
                .contains("REDMI Turbo 5", "小米自带线充电宝 20000 67W", "实际协商功率未确认");
        assertThat(catalogue.compatibilityForTurns(List.of("红米Note17用自带线10000 165W能到多少？")).text())
                .contains("REDMI Note 17", "小米自带线充电宝 10000 165W", "实际协商功率未确认");
        assertThat(catalogue.compatibilityForTurns(List.of("K90 Pro Max 搭配立式风冷无线充Pro")).text())
                .contains("REDMI K90 Pro Max", "小米50W立式风冷无线充 Pro", "实际协商功率未确认");
        assertThat(catalogue.compatibilityForTurns(List.of("红米 K90 配小米 90W 套装?")).text())
                .contains("请确认本次要核对的充电配件具体型号", "铭牌", "只能缩小范围");
        assertThat(catalogue.compatibilityForTurns(List.of("红米Turbo 5 配 20000 自带线 167 瓦的充电宝")).text())
                .contains("请确认本次要核对的充电配件具体型号", "铭牌", "只能缩小范围");
        var unidentified = catalogue.compatibilityForTurns(List.of("手机包装没了，充电配件铭牌只看得见 60W 和 USB-C。"));
        assertThat(unidentified.clarification()).isTrue();
        assertThat(unidentified.chargingEvidence()).containsEntry("level", "clarification")
                .doesNotContainKeys("phone", "accessory", "rated_output");
        assertThat(unidentified.sources()).isEmpty();
        assertThat(unidentified.text()).contains("手机和充电配件具体型号", "系统设置", "铭牌", "只能缩小范围",
                "实际协商功率待确认");
        var reformatted = catalogue.compatibilityForTurns(List.of(
                "活动登记中有 Xiaomi 17 和小米100W双口车载充电器套装 (1A1C)。麻烦把说明改成可打印的核验记录。"));
        assertThat(reformatted.clarification()).isFalse();
        assertThat(reformatted.chargingEvidence()).containsEntry("phone", "xiaomi-17")
                .containsEntry("accessory", "mi-product-19586").containsEntry("level", "no_pair_data");
        assertThat(reformatted.sources()).hasSize(2);
        var unknownReplacement = catalogue.compatibilityForTurns(List.of(
                "原来登记了 Xiaomi 17 和小米100W双口车载充电器套装 (1A1C)，手机改成未收录的新样机。"));
        assertThat(unknownReplacement.clarification()).isTrue();
        assertThat(unknownReplacement.chargingEvidence()).doesNotContainKeys("phone", "accessory");

        var carCharger = catalogue.compatibilityForTurns(List.of("车充型号是小米1A1C 100W。",
                "米17普通款用个车充，能跑100W吗？"));
        assertThat(carCharger.chargingEvidence()).containsEntry("phone", "xiaomi-17")
                .containsEntry("accessory", "mi-100w-car-1a1c").containsEntry("level", "no_pair_data");
        assertThat(carCharger.sources()).hasSize(2);
        var ultra = catalogue.compatibilityForTurns(List.of("是小米30W磁吸无线充。",
                "17U配手里那个磁吸无线充可以满多少？"));
        assertThat(ultra.chargingEvidence()).containsEntry("phone", "xiaomi-17-ultra")
                .containsEntry("accessory", "mi-30w-magnet").containsEntry("level", "no_pair_data");
        assertThat(catalogue.compatibilityForTurns(List.of("117U配小米30W磁吸无线充")).text())
                .contains("请确认本次要核对的手机具体型号", "系统设置").doesNotContain("铭牌");
        assertThat(catalogue.compatibilityForTurns(List.of("小米17用100W车充")).text())
                .contains("请确认本次要核对的充电配件具体型号", "铭牌", "只能缩小范围");
        assertThat(catalogue.compatibilityForTurns(List.of("红米K80普通款。", "小米90W套装一直充到90吗？")).text())
                .contains("请确认本次要核对的充电配件具体型号", "铭牌", "只能缩小范围");
        assertThat(catalogue.compatibilityForTurns(List.of("是小米90W充电器套装。", "红米K80普通款。")).chargingEvidence())
                .containsEntry("phone", "redmi-k80").containsEntry("accessory", "mi-90w-charger-kit");
        assertThat(catalogue.compatibilityForTurns(List.of("换一组，配件是PB2165。", "红米K80配PB2165。")).text())
                .contains("请确认本次要核对的手机具体型号", "系统设置").doesNotContain("铭牌");
    }

    @Test
    void selectsQuickRepairForTheCurrentQuestionAndKeepsGenericAfterSalesSeparate() {
        try (var client = McpClientBuilder.create("specagent-quick-repair-test")
                .streamableHttpTransport("http://127.0.0.1:" + port + "/mcp")
                .header("X-SpecAgent-Mcp-Token", "mcp-test-token")
                .buildSync()) {
            client.initialize().block(Duration.ofSeconds(5));
            var quickRepair = client.callTool("store_policy", Map.of("topic", "售后"),
                            Map.of("io.github.qyl66.specagent/user_turns",
                                    List.of("到店一小时修好要哪些条件，怎么约？")))
                    .block(Duration.ofSeconds(5));
            assertThat(quickRepair.isError()).isFalse();
            assertThat(((TextContent) quickRepair.content().get(0)).text())
                    .contains("保内", "填写资料并选择时间", "https://www.mi.com/service/quick-repair")
                    .doesNotContain("salesupport", "演示号源", "官方保证一小时完成", "标识");
            assertThat(quickRepair.meta()).containsEntry("io.github.qyl66.specagent/sources", List.of(
                    Map.of("title", "小米到店快修与预约", "url", "https://www.mi.com/service/quick-repair",
                            "checkedOn", "2026-11-20")));
            assertThat(quickRepair.meta()).containsEntry("io.github.qyl66.specagent/quick_repair_verified", true);

            var afterSales = client.callTool("store_policy", Map.of("topic", "售后"),
                            Map.of("io.github.qyl66.specagent/user_turns",
                                    List.of("我问的是售后进度，不是快修。", "到店一小时修好怎么约？")))
                    .block(Duration.ofSeconds(5));
            assertThat(afterSales.isError()).isFalse();
            assertThat(afterSales.meta()).doesNotContainKey("io.github.qyl66.specagent/quick_repair_verified");
            assertThat(((TextContent) afterSales.content().get(0)).text())
                    .contains("salesupport").doesNotContain("quick-repair");

            var explicit = client.callTool("store_policy", Map.of("topic", "一小时快修"))
                    .block(Duration.ofSeconds(5));
            assertThat(explicit.isError()).isFalse();
            assertThat(((TextContent) explicit.content().get(0)).text()).contains("quick-repair");
        }
    }

    @Test
    void reportsExactScreenDifferenceWithoutRelyingOnModelUnitConversion() {
        try (var client = McpClientBuilder.create("specagent-compare-test")
                .streamableHttpTransport("http://127.0.0.1:" + port + "/mcp")
                .header("X-SpecAgent-Mcp-Token", "mcp-test-token")
                .buildSync()) {
            client.initialize().block(Duration.ofSeconds(5));
            var result = client.callTool("store_compare", Map.of("first", "K90", "second", "K90 Pro"))
                    .block(Duration.ofSeconds(5));
            assertThat(result).isNotNull();
            assertThat(result.isError()).isFalse();
            assertThat(((TextContent) result.content().get(0)).text())
                    .contains("0.31 英寸（0.7874 厘米）", "https://www.mi.com/test-phone", "https://www.mi.com/test-phone-pro");
        }
    }

    @Test
    void mapsUnresponsivePowerButtonToOfficialPowerOnSource() {
        try (var client = McpClientBuilder.create("specagent-power-on-test")
                .streamableHttpTransport("http://127.0.0.1:" + port + "/mcp")
                .header("X-SpecAgent-Mcp-Token", "mcp-test-token")
                .buildSync()) {
            client.initialize().block(Duration.ofSeconds(5));
            var result = client.callTool("store_support", Map.of("symptom", "按电源键屏幕没反应"))
                    .block(Duration.ofSeconds(5));
            assertThat(result).isNotNull();
            assertThat(result.isError()).isFalse();
            assertThat(((TextContent) result.content().get(0)).text()).contains("无法开机", "https://www.mi.com/service/support");
            assertThat(StoreTools.supportTopic("充电慢")).isEqualTo("充电慢");
        }
    }

    @Test
    void returnsRealSourcesAndWithholdsUnconfirmedSeriesPowerOverMcp() {
        try (var client = McpClientBuilder.create("specagent-sources-test")
                .streamableHttpTransport("http://127.0.0.1:" + port + "/mcp")
                .header("X-SpecAgent-Mcp-Token", "mcp-test-token")
                .buildSync()) {
            client.initialize().block(Duration.ofSeconds(5));
            var result = client.callTool("store_compatibility", Map.of("model", "K90", "accessory", "PB2165"))
                    .block(Duration.ofSeconds(5));
            assertThat(result).isNotNull();
            assertThat(result.isError()).isFalse();
            assertThat(((TextContent) result.content().get(0)).text())
                    .contains("系列级", "实际协商功率未确认", "165W")
                    .doesNotContain("33–120W");
            assertThat(result.meta()).containsEntry("io.github.qyl66.specagent/sources", List.of(
                    Map.of("title", "REDMI K90", "url", "https://www.mi.com/test-phone", "checkedOn", "2026-11-20"),
                    Map.of("title", "PB2165", "url", "https://www.mi.com/test-accessory", "checkedOn", "2026-11-20")));
            Map<?, ?> evidence = (Map<?, ?>) result.meta().get("io.github.qyl66.specagent/charging_evidence");
            assertThat(evidence.get("level")).isEqualTo("series_only");
            assertThat(evidence.get("phoneVersion").toString()).matches("[a-f0-9]{64}");
            assertThat(evidence.get("accessoryVersion").toString()).matches("[a-f0-9]{64}")
                    .isNotEqualTo(evidence.get("phoneVersion"));

            Map<String, Object> guessed = Map.of("model", "K90", "accessory", "PB2165");
            var missing = client.callTool("store_compatibility", guessed,
                            Map.of("io.github.qyl66.specagent/user_turns", List.of("替别人查 PB2165 能跑多少瓦？", "我自己用 K90")))
                    .block(Duration.ofSeconds(5));
            assertThat(missing.isError()).isTrue();
            assertThat(((TextContent) missing.content().get(0)).text()).contains("请确认本次要核对的手机具体型号", "系统设置").doesNotContain("铭牌");

            var explicit = client.callTool("store_compatibility", guessed,
                            Map.of("io.github.qyl66.specagent/user_turns",
                                   List.of("不是普通 K90，而是 K90 Pro", "K90 配 PB2165 有多少瓦？")))
                    .block(Duration.ofSeconds(5));
            assertThat(explicit.isError()).isFalse();
            assertThat(((TextContent) explicit.content().get(0)).text())
                    .contains("REDMI K90 Pro", "55 W", "具体配对证据").doesNotContain("33–120W");

            var exactAfterWatts = client.callTool("store_compatibility", guessed,
                            Map.of("io.github.qyl66.specagent/user_turns",
                                    List.of("充电宝是小米20000 165W PB2165。", "我的米15pro能从这块充电宝吃多少功率？")))
                    .block(Duration.ofSeconds(5));
            assertThat(exactAfterWatts.isError()).isFalse();
            assertThat(((TextContent) exactAfterWatts.content().get(0)).text()).contains("Xiaomi 15 Pro", "PB2165", "实际协商功率未确认");
            var unrelatedSuffix = client.callTool("store_compatibility", guessed,
                            Map.of("io.github.qyl66.specagent/user_turns", List.of("用 K90 配 XPB2165")))
                    .block(Duration.ofSeconds(5));
            assertThat(unrelatedSuffix.isError()).isTrue();
        }
    }

    @Test
    void resolvesExplicitReturnToTheFirstPhoneWithoutReusingCancelledModelArguments() {
        try (var client = McpClientBuilder.create("specagent-pair-rollback")
                .streamableHttpTransport("http://127.0.0.1:" + port + "/mcp")
                .header("X-SpecAgent-Mcp-Token", "mcp-test-token")
                .buildSync()) {
            client.initialize().block(Duration.ofSeconds(5));
            var args = Map.<String, Object>of("model", "K90 Pro", "accessory", "PB2165");
            var rolledBack = client.callTool("store_compatibility", args, Map.of("io.github.qyl66.specagent/user_turns",
                            List.of("先换成 K90 Pro，等等，手机用回最初提到的那部。充电宝照旧。",
                                    "我用 K90 配 PB2165 查一下充电兼容。")))
                    .block(Duration.ofSeconds(5));
            assertThat(rolledBack).isNotNull();
            assertThat(rolledBack.isError()).isFalse();
            var evidence = (Map<?, ?>) rolledBack.meta().get("io.github.qyl66.specagent/charging_evidence");
            assertThat(evidence.get("phone")).isEqualTo("redmi-k90");
            assertThat(evidence.get("accessory")).isEqualTo("pb2165");

            var separateTurn = client.callTool("store_compatibility", args, Map.of("io.github.qyl66.specagent/user_turns",
                            List.of("还是用最初的手机。", "换成 K90 Pro。", "K90 配 PB2165。")))
                    .block(Duration.ofSeconds(5));
            evidence = (Map<?, ?>) separateTurn.meta().get("io.github.qyl66.specagent/charging_evidence");
            assertThat(evidence.get("phone")).isEqualTo("redmi-k90");

            var differentSlots = client.callTool("store_compatibility", args, Map.of("io.github.qyl66.specagent/user_turns",
                            List.of("手机用回最初那部。充电宝改成 PB2165。", "把手机换成 K90 Pro。", "K90 配 PB2165。")))
                    .block(Duration.ofSeconds(5));
            evidence = (Map<?, ?>) differentSlots.meta().get("io.github.qyl66.specagent/charging_evidence");
            assertThat(evidence.get("phone")).isEqualTo("redmi-k90");

            var overwritten = client.callTool("store_compatibility", args, Map.of("io.github.qyl66.specagent/user_turns",
                            List.of("手机用回最初那部，不对，我最后还是换成 K90 Pro。", "K90 配 PB2165。")))
                    .block(Duration.ofSeconds(5));
            evidence = (Map<?, ?>) overwritten.meta().get("io.github.qyl66.specagent/charging_evidence");
            assertThat(evidence.get("phone")).isEqualTo("redmi-k90-pro");

            var ambiguous = client.callTool("store_compatibility", args, Map.of("io.github.qyl66.specagent/user_turns",
                            List.of("先改成 K90 Pro，算了，手机回到最初那款。", "K90 和小米15 Pro 考虑配 PB2165。")))
                    .block(Duration.ofSeconds(5));
            assertThat(ambiguous.isError()).isTrue();
            assertThat(((TextContent) ambiguous.content().get(0)).text()).contains("手机具体型号");

            var newScope = client.callTool("store_compatibility", args, Map.of("io.github.qyl66.specagent/user_turns",
                            List.of("替朋友看 PB2165，手机用回最初那部。", "我自己的 K90 配 PB2165。")))
                    .block(Duration.ofSeconds(5));
            assertThat(newScope.isError()).isTrue();

            var clipped = client.callTool("store_compatibility", args, Map.of("io.github.qyl66.specagent/user_turns",
                            List.of("手机用回最初那部。", "先换成 K90 Pro。", "再想想。", "先查一下。", "其他不变。", "K90 配 PB2165。")))
                    .block(Duration.ofSeconds(5));
            assertThat(clipped.isError()).isTrue();
        }
    }

    @Test
    void preservesOnlyAnExplicitlyCarriedAccessoryWhenThePersonChanges() {
        try (var client = McpClientBuilder.create("specagent-explicit-carry")
                .streamableHttpTransport("http://127.0.0.1:" + port + "/mcp")
                .header("X-SpecAgent-Mcp-Token", "mcp-test-token").buildSync()) {
            client.initialize().block(Duration.ofSeconds(5));
            var args = Map.<String, Object>of("model", "K90", "accessory", "PB2165");
            String meta = "io.github.qyl66.specagent/user_turns";
            String previous = "自己的 K90 用 PB2165 核对快充。";
            var carried = client.callTool("store_compatibility", args, Map.of(meta,
                            List.of("给我爸看 K90 Pro 的充电。配件继续用上一轮那款。", previous)))
                    .block(Duration.ofSeconds(5));
            assertThat(carried.isError()).isFalse();
            var evidence = (Map<?, ?>) carried.meta().get("io.github.qyl66.specagent/charging_evidence");
            assertThat(evidence.get("phone")).isEqualTo("redmi-k90-pro");
            assertThat(evidence.get("accessory")).isEqualTo("pb2165");

            var missingPhone = client.callTool("store_compatibility", args, Map.of(meta,
                            List.of("帮家人看看。充电宝沿用刚才那款。", previous)))
                    .block(Duration.ofSeconds(5));
            assertThat(missingPhone.isError()).isTrue();
            assertThat(((TextContent) missingPhone.content().get(0)).text()).contains("手机具体型号");

            for (String question : List.of("帮家人查 K90 Pro 的快充。", "帮家人问 K90 Pro，配件不用之前的。")) {
                var missing = client.callTool("store_compatibility", args, Map.of(meta, List.of(question, previous)))
                        .block(Duration.ofSeconds(5));
                assertThat(missing.isError()).isTrue();
                assertThat(((TextContent) missing.content().get(0)).text()).contains("充电配件具体型号");
            }
        }
    }

    @Test
    void doesNotRestoreRetiredDevicesWhenAReplacementIsUnknown() {
        try (var client = McpClientBuilder.create("specagent-unknown-replacement")
                .streamableHttpTransport("http://127.0.0.1:" + port + "/mcp")
                .header("X-SpecAgent-Mcp-Token", "mcp-test-token").buildSync()) {
            client.initialize().block(Duration.ofSeconds(5));
            var old = Map.<String, Object>of("model", "K90", "accessory", "PB2165");
            String meta = "io.github.qyl66.specagent/user_turns";
            String previous = "上一回合按 K90 和 PB2165 核对快充。";
            var newPhone = client.callTool("store_compatibility", old,
                            Map.of(meta, List.of("手机型号换成未收录的测试机。充电宝原样。", previous)))
                    .block(Duration.ofSeconds(5));
            var newAccessory = client.callTool("store_compatibility", old,
                            Map.of(meta, List.of("充电配件已经改成一款未收录的适配器。手机没换。", previous)))
                    .block(Duration.ofSeconds(5));
            assertThat(newPhone.isError()).isTrue();
            assertThat(((TextContent) newPhone.content().get(0)).text()).contains("手机具体型号").doesNotContain("铭牌");
            assertThat(newAccessory.isError()).isTrue();
            assertThat(((TextContent) newAccessory.content().get(0)).text()).contains("充电配件具体型号");
        }
    }

    @SpringBootConfiguration
    @EnableAutoConfiguration(exclude = DataSourceAutoConfiguration.class)
    @Import({McpServerConfig.class, McpAccessConfiguration.class, StoreTools.class})
    static class Application {
        @Bean
        StoreCatalog catalogue() throws Exception {
            StoreCatalog catalogue = spy(new StoreCatalog(null));
            ObjectMapper json = new ObjectMapper();
            var phone = new Entry("redmi-k90", "phone", "REDMI K90", "k90-series",
                    "https://www.mi.com/test-phone", "2026-11-20",
                    json.readTree("{\"aliases\":[\"K90\"],\"fields\":{\"快充协议\":\"PD\",\"屏幕\":\"6.59 英寸 OLED\"}}"));
            var accessory = new Entry("pb2165", "accessory", "PB2165", "",
                    "https://www.mi.com/test-accessory", "2026-11-20",
                    json.readTree("""
                            {"fields":{"输出":"双口合计 165W"},"compatibility":[
                            {"phoneSeries":"k90-series","statement":"本系列支持 33–120W"},
                            {"phoneId":"redmi-k90-pro","statement":"测试条件下 55 W"}]}
                            """));
            var pro = new Entry("redmi-k90-pro", "phone", "REDMI K90 Pro", "k90-series",
                    "https://www.mi.com/test-phone-pro", "2026-11-20",
                    json.readTree("{\"aliases\":[\"K90 Pro\"],\"fields\":{\"快充协议\":\"PD\",\"屏幕\":\"6.9 英寸 OLED\"}}"));
            var xiaomi = new Entry("xiaomi-15-pro", "phone", "Xiaomi 15 Pro", "xiaomi-15-series",
                    "https://www.mi.com/test-xiaomi", "2026-11-20",
                    json.readTree("{\"aliases\":[\"小米15 Pro\"],\"fields\":{\"快充协议\":\"PD\"}}"));
            doReturn(List.of(phone, pro, xiaomi)).when(catalogue).entries("phone");
            doReturn(List.of(accessory)).when(catalogue).entries("accessory");
            var afterSales = new Entry("aftersale", "policy", "通用售后", "售后",
                    "https://www.mi.com/service/salesupport", "2026-11-20", json.readTree("""
                    {"aliases":["售后"],"fields":{"申请":"通过订单提交售后申请"}}
                    """));
            var quickRepair = new Entry("quick-repair", "policy", "小米到店快修与预约", "售后",
                    "https://www.mi.com/service/quick-repair", "2026-11-20", json.readTree("""
                    {"aliases":["快修","一小时快修"],"fields":{"服务对象":"小米与 REDMI 手机的预约维修",
                    "快修范围":"含保内等条件","官方预约":"登录官方页面填写资料并选择时间；本项目写入的是演示号源",
                    "内部备注":"官方保证一小时完成"}}
                    """));
            doReturn(List.of(afterSales, quickRepair)).when(catalogue).entries("policy");
            var powerOn = new Entry("power-on", "fault", "手机无法开机", "技术支持",
                    "https://www.mi.com/service/support", "2026-11-20",
                    json.readTree("{\"fields\":{\"核验入口\":\"小米帮助中心\"}}"));
            doReturn(List.of(powerOn)).when(catalogue).entries("fault");
            return catalogue;
        }
    }
}
