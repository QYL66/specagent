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

package io.github.qyl66.specagent.agent.skill;

import cn.hutool.crypto.digest.DigestUtil;
import io.agentscope.core.ReActAgent;
import io.agentscope.core.agent.RuntimeContext;
import io.agentscope.core.message.Msg;
import io.agentscope.core.message.TextBlock;
import io.agentscope.core.message.ToolResultBlock;
import io.agentscope.core.message.ToolUseBlock;
import io.agentscope.core.message.UserMessage;
import io.agentscope.core.model.ChatResponse;
import io.agentscope.core.model.GenerateOptions;
import io.agentscope.core.model.Model;
import io.agentscope.core.model.ToolSchema;
import io.github.qyl66.specagent.agent.memory.AgentMemoryItem;
import io.github.qyl66.specagent.agent.memory.AgentMemoryProperties;
import io.github.qyl66.specagent.agent.memory.AgentMemoryRepository;
import io.github.qyl66.specagent.agent.memory.AgentMemorySnapshot;
import io.github.qyl66.specagent.agent.memory.AgentUserMemoryMiddleware;
import io.github.qyl66.specagent.agent.tool.AgentToolCatalog;
import io.github.qyl66.specagent.agent.tool.StorefrontAnswerPolicy;
import io.github.qyl66.specagent.rag.core.skill.AgentSkill;
import io.github.qyl66.specagent.rag.core.skill.AgentSkillRegistry;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import reactor.core.publisher.Flux;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.regex.Pattern;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class StorefrontSkillMatrixTest {
    @Test
    void routesLongRollbackFollowupOnlyWhenTheRecentConversationWasAboutPairing() {
        String followup = "刚说要换一款只是临时想法，手机用回最初提到的那部。请按这个调整继续，原来那只配件照旧。";
        assertThat(StorefrontAnswerPolicy.detect(List.of(followup, "想做一次快充咨询，请记录这两件商品。")))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.detect(List.of(followup, "帮我比较两款手机的屏幕和相机。")))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
    }

    @Test
    void preservesIndependentRepairAndPowerIntentsAndExplicitAccessoryCarry() {
        assertThat(StorefrontAnswerPolicy.detect(List.of(
                "官方到店维修在哪里预约？同时想知道标签数据能否确定实际充电功率。")))
                .isEqualTo(StorefrontAnswerPolicy.REPAIR_AND_LABEL_POWER);
        assertThat(StorefrontAnswerPolicy.detect(List.of("预约页打不开，有官网吗？想看服务点还能否接单。")))
                .isEqualTo(StorefrontAnswerPolicy.QUICK_REPAIR);
        assertThat(StorefrontAnswerPolicy.detect(List.of(
                "我其实不问维修入口，请说配件铭牌能否判断实际功率。")))
                .isNotEqualTo(StorefrontAnswerPolicy.REPAIR_AND_LABEL_POWER);
        assertThat(StorefrontAnswerPolicy.detect(List.of(
                "现在替同事查询另一台机器，继续刚才的查询，配件仍用上一轮。",
                "这两件商品是快充咨询对象。")))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
    }

    @ParameterizedTest(name = "skills={0}, memory={1}, code={2}")
    @CsvSource({
            "true,true,store_charging_compatibility", "true,false,store_charging_compatibility",
            "false,true,store_charging_compatibility", "false,false,store_charging_compatibility",
            "true,true,store_charging_troubleshooting", "true,false,store_charging_troubleshooting",
            "false,true,store_charging_troubleshooting", "false,false,store_charging_troubleshooting"
    })
    void observesRealSeedTextInTheNextReasoningRound(boolean skills, boolean memory, String code) throws Exception {
        Path seed = Path.of("..", "resources", "database", "specagent_seed.sql");
        if (!Files.isRegularFile(seed)) {
            seed = Path.of("resources", "database", "specagent_seed.sql");
        }
        String sql = Files.readString(seed);
        String body = sql.substring(sql.indexOf("'" + code + "'")).split(Pattern.quote("$skill$"), 3)[1].strip();
        var registry = mock(AgentSkillRegistry.class);
        var skill = new AgentSkill(code, code, "商店充电咨询", body, List.of());
        List<AgentSkill> enabled = skills ? List.of(skill) : List.of();
        when(registry.listEnabled()).thenReturn(enabled);
        when(registry.findByCode(code)).thenReturn(skills ? skill : null);
        var memoryStore = mock(AgentMemoryRepository.class);
        String pastPhone = "用户曾在其他会话说自己使用旧机型 Omega 900";
        var memoryState = memory ? new AgentMemorySnapshot(List.of(new AgentMemoryItem("1", pastPhone, null, null)))
                : AgentMemorySnapshot.empty();
        when(memoryStore.loadSnapshot("eval-user")).thenReturn(memoryState);
        var properties = new AgentMemoryProperties();
        properties.setLongTermEnabled(memory);
        var catalog = new AgentToolCatalog(null, null, null, properties, null, registry);
        var toolkit = catalog.buildToolkit(new AgentToolCatalog.ResolvedCatalog("知识检索", null, List.of(), List.of(), enabled));
        var calls = new AtomicInteger();
        Model replacement = new Model() {
            @Override
            public Flux<ChatResponse> stream(List<Msg> messages, List<ToolSchema> tools, GenerateOptions options) {
                int step = calls.incrementAndGet();
                assertThat(messages.stream().map(Msg::getTextContent)).noneMatch(text -> text != null && text.contains(pastPhone));
                var names = tools.stream().map(ToolSchema::getName).toList();
                assertThat(names.contains("load_skill")).isEqualTo(skills);
                if (skills && step == 1) {
                    return Flux.just(ChatResponse.builder().finishReason("tool_calls").content(List.of(
                            ToolUseBlock.builder().id("review-skill").name("load_skill")
                                    .input(Map.of("skill_code", code))
                                    .content("{\"skill_code\":\"" + code + "\"}").build())).build());
                }
                if (skills) {
                    assertThat(messages).anySatisfy(msg ->
                            assertThat(msg.getContentBlocks(ToolResultBlock.class)).anySatisfy(result -> {
                                assertThat(result.getMetadata()).containsEntry(SkillLoadTool.LOADED_SKILL_METADATA_KEY, code);
                                assertThat(result.getMetadata()).containsEntry(SkillLoadTool.LOADED_SKILL_SHA256_METADATA_KEY,
                                        DigestUtil.sha256Hex(body));
                                assertThat(result.getOutput()).anySatisfy(block ->
                                        assertThat(((TextBlock) block).getText()).contains(body));
                            }));
                }
                return Flux.just(ChatResponse.builder().finishReason("stop")
                        .content(List.of(TextBlock.builder().text("本地模型替身结束。").build())).build());
            }

            @Override
            public String getModelName() {
                return "local-specagent-skill-witness";
            }
        };
        var agent = ReActAgent.builder().name("skill-witness").sysPrompt("使用启用的技能")
                .model(replacement).toolkit(toolkit).middleware(new AgentUserMemoryMiddleware(memoryStore))
                .maxIters(3).build();
        String query = code.endsWith("compatibility") ? "这个充电宝能给我的手机跑多少瓦？" : "充电时手机发烫怎么办？";
        assertThat(agent.call(List.of(new UserMessage(query)),
                RuntimeContext.builder().userId("eval-user").sessionId(code).build())
                .block(Duration.ofSeconds(7))).isNotNull();
        assertThat(calls).hasValue(skills ? 2 : 1);
    }

    @Test
    void recognizableFailuresSelectDeterministicPolicy() {
        assertThat(StorefrontAnswerPolicy.detect(List.of("换了根线还没反应又发烫，先咋处理？")))
                .isEqualTo(StorefrontAnswerPolicy.CHARGING_HAZARD);
        assertThat(StorefrontAnswerPolicy.detect(List.of("插线后一直慢充，没有明显发热")))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
        assertThat(StorefrontAnswerPolicy.detect(List.of("17U和K90顶配，典型电池各是多少？")))
                .isEqualTo(StorefrontAnswerPolicy.AMBIGUOUS_TRIM);
        assertThat(StorefrontAnswerPolicy.detect(List.of("米15pro用小米自带线20000 22.5W，实测一定22.5w吗？")))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.detect(List.of("这块两万165W的我用能满速吗？")))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.detect(List.of("用小米17 Pro，配件是PB2165。", "这块两万165W的我用能满速吗？")))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.PAIRING.safeAnswer(null, "这套肯定满速。", "这块两万165W的我用能满速吗？"))
                .contains("请确认本次要核对的手机具体型号", "系统设置").doesNotContain("铭牌");
        assertThat(StorefrontAnswerPolicy.PAIRING.safeAnswer(null, null, "K90 系列配 PB2165，能跑多少？"))
                .contains("请确认本次要核对的手机具体型号", "系统设置").doesNotContain("铭牌");
        assertThat(StorefrontAnswerPolicy.PAIRING.safeAnswer(null, null, "我的是小米 15 Pro，手头的无线充能到 50 瓦不？"))
                .contains("请确认本次要核对的充电配件具体型号", "铭牌", "只能缩小范围");
        assertThat(StorefrontAnswerPolicy.PAIRING.safeAnswer(null, "肯定能满速", "小米17 Pro 搭 PB2165"))
                .contains("实际协商功率待核实").doesNotContain("肯定", "请确认本次");
        assertThat(StorefrontAnswerPolicy.detect(List.of("到店所谓一小时修好，谁都能用吗，官方怎么约？")))
                .isEqualTo(StorefrontAnswerPolicy.QUICK_REPAIR);
        assertThat(StorefrontAnswerPolicy.detect(List.of("听说有到店 １ 小时修好，哪些门店能换屏？")))
                .isEqualTo(StorefrontAnswerPolicy.QUICK_REPAIR);
        assertThat(StorefrontAnswerPolicy.detect(List.of("我问的是商城订单的售后进度，不是快修。怎么查？")))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
        assertThat(StorefrontAnswerPolicy.detect(List.of("怎么查售后进度？", "一小时快修怎么预约？")))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
    }

    @Test
    void distinguishesAccessoryOutputFromBatteryChargePercentage() {
        String accessory = "我拿小米90W套装就能一直充到90吗？";
        assertThat(StorefrontAnswerPolicy.detect(List.of(accessory))).isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.detect(List.of("红米K80普通款。", accessory)))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.detect(List.of("电池为什么只能充到90%？")))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
        assertThat(StorefrontAnswerPolicy.detect(List.of("这台手机电池建议充到90吗？")))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
        assertThat(StorefrontAnswerPolicy.detect(List.of("谢谢，明白了。", accessory)))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
        assertThat(StorefrontAnswerPolicy.detect(List.of("我的充电宝能不能带上飞机？")))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
        assertThat(StorefrontAnswerPolicy.detect(List.of("是小米30W磁吸无线充。", "17U配手里那个磁吸无线充可以满多少？")))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.detect(List.of("是自带线10000 165W那款。", "红米Note17普通版连我那个充电宝能不能满速？")))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.detect(List.of("换一组，配件是PB2165。", accessory)))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
    }

    @Test
    void recognizesMissingChargingIdentifiersAndKeepsAccessoryFieldGuidanceSeparate() {
        String unclear = "盒上写着无线快充，想确认我这台手机实际充电速度。";
        assertThat(StorefrontAnswerPolicy.detect(List.of(unclear))).isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.detect(List.of("手机设置里哪个字段是型号，配件又该看什么？", unclear)))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
        String unidentified = "红米 K80 已确认，配件上写着快充套装，没有具体型号。";
        assertThat(StorefrontAnswerPolicy.detect(List.of(unidentified))).isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.detect(List.of("只看得见 65W 套装，有什么办法核对？", unidentified)))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
        assertThat(StorefrontAnswerPolicy.detect(List.of("那个 65W 套装现在价格多少？", unidentified)))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
        assertThat(StorefrontAnswerPolicy.detect(List.of("无线耳机包装没有具体型号，哪里可以问客服？")))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);

        assertThat(StorefrontAnswerPolicy.detect(List.of("比较充电宝时只看自带线，需要检查哪些规格？")))
                .isEqualTo(StorefrontAnswerPolicy.ACCESSORY_CABLE_GUIDE);
        assertThat(StorefrontAnswerPolicy.ACCESSORY_CABLE_GUIDE.safeAnswer(null, null, null))
                .contains("一体式", "包装清单", "https://www.mi.com/shop").doesNotContain("手机型号");
        assertThat(StorefrontAnswerPolicy.detect(List.of("帮我查两款充电宝的自带线和输出，分别是 PB2165 和 PB1050。")))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
    }

    @Test
    void distinguishesConversationRecapFromANewPairLookup() {
        String preceding = "红米 K90 Pro Max 配 PB2165，能跑多少瓦？";
        assertThat(StorefrontAnswerPolicy.detect(List.of("只回顾这次会话，后来更正的当前设备是哪款？"
                + "领券需求是否已撤回？PB2165 实际配对功率是否已确认？按三项回答。", preceding)))
                .isEqualTo(StorefrontAnswerPolicy.STANDARD);
        assertThat(StorefrontAnswerPolicy.detect(List.of("只回顾这次对话的机型，然后重新核对 PB2165 配这台的实际功率。", preceding)))
                .isEqualTo(StorefrontAnswerPolicy.PAIRING);
    }
}
