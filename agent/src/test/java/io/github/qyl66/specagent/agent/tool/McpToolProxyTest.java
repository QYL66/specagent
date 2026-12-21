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

import io.github.qyl66.specagent.agent.dto.AgentSource;
import io.github.qyl66.specagent.agent.skill.AgentSkillMaskingMiddleware;
import io.github.qyl66.specagent.agent.tool.AgentMcpClients.RemoteTool;
import io.github.qyl66.specagent.agent.tool.AgentToolCatalog.McpToolBinding;
import io.agentscope.core.ReActAgent;
import io.agentscope.core.agent.RuntimeContext;
import io.agentscope.core.message.TextBlock;
import io.agentscope.core.message.ToolResultBlock;
import io.agentscope.core.message.ToolResultState;
import io.agentscope.core.message.ToolUseBlock;
import io.agentscope.core.message.UserMessage;
import io.agentscope.core.message.Msg;
import io.agentscope.core.model.ChatResponse;
import io.agentscope.core.model.GenerateOptions;
import io.agentscope.core.model.Model;
import io.agentscope.core.model.ToolSchema;
import io.agentscope.core.tool.Toolkit;
import io.agentscope.core.tool.ToolCallParam;
import io.agentscope.core.tool.mcp.McpClientWrapper;
import io.agentscope.core.tool.mcp.McpMeta;
import io.modelcontextprotocol.spec.McpSchema.CallToolResult;
import io.modelcontextprotocol.spec.McpSchema.JsonSchema;
import io.modelcontextprotocol.spec.McpSchema.TextContent;
import io.modelcontextprotocol.spec.McpSchema.Tool;
import io.modelcontextprotocol.spec.McpSchema.ToolAnnotations;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.mockito.ArgumentCaptor;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Flux;

import java.util.List;
import java.time.Clock;
import java.time.Duration;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.CancellationException;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class McpToolProxyTest {

    private static final String TOOL_ID = "query_order";
    private McpClientWrapper client;
    private McpToolProxy tool;

    @BeforeEach
    void setUp() {
        client = mock(McpClientWrapper.class);
        when(client.getName()).thenReturn("default");
        Tool definition = Tool.builder()
                .name(TOOL_ID)
                .description("查询订单")
                .inputSchema(new JsonSchema("object", Map.of(), List.of(), null, null, null))
                .build();
        tool = new McpToolProxy(McpToolBinding.of(TOOL_ID, "订单查询", "查询订单", false,
                new RemoteTool(definition, client)));
    }

    @Test
    void shouldPassIdentityThroughAgentScopeMeta() {
        when(client.callTool(eq(TOOL_ID), anyMap(), anyMap())).thenReturn(Mono.just(CallToolResult.builder()
                .content(List.of(new TextContent("订单查询结果")))
                .isError(false)
                .build()));
        RuntimeContext context = RuntimeContext.builder()
                .userId("2001")
                .put(McpMeta.class, new McpMeta(AgentMcpMeta.ofUser("2001")))
                .build();

        assertThat(Objects.requireNonNull(tool.callAsync(param(context)).block()).getState()).isEqualTo(ToolResultState.SUCCESS);
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> meta = ArgumentCaptor.forClass(Map.class);
        verify(client).callTool(eq(TOOL_ID), anyMap(), meta.capture());
        assertThat(meta.getValue()).containsEntry(AgentMcpMeta.USER_ID_KEY, "2001");
    }

    @Test
    void forwardsOnlyOfficialCatalogueSourcesOutsideTheToolText() {
        String name = "store_product";
        Tool definition = Tool.builder().name(name).description("商品规格")
                .inputSchema(new JsonSchema("object", Map.of(), List.of(), null, null, null)).build();
        McpToolProxy catalogueTool = new McpToolProxy(McpToolBinding.of(name, "商品规格", "查询商品", false,
                new RemoteTool(definition, client)));
        when(client.callTool(eq(name), anyMap(), anyMap())).thenReturn(Mono.just(CallToolResult.builder()
                .content(List.of(new TextContent("商品规格")))
                .meta(Map.of("io.github.qyl66.specagent/sources", List.of(
                        Map.of("title", "规格页", "url", "https://www.mi.com/catalogue", "checkedOn", "2026-11-20"),
                        Map.of("title", "无关链接", "url", "https://www.mi.com.example.org/catalogue"))))
                .isError(false).build()));
        var facts = new AgentToolExecutionFacts("catalogue-run", Clock.systemUTC());
        RuntimeContext context = RuntimeContext.builder().put(AgentToolExecutionFacts.RUNTIME_CONTEXT_KEY, facts).build();
        ToolResultBlock result = catalogueTool.callAsync(ToolCallParam.builder().runtimeContext(context)
                .toolUseBlock(ToolUseBlock.builder().name(name).id("catalogue-call").input(Map.of()).build())
                .input(Map.of()).build()).block();

        assertThat(result).isNotNull();
        assertThat(result.getOutput()).singleElement().isInstanceOfSatisfying(TextBlock.class,
                text -> assertThat(text.getText()).isEqualTo("商品规格"));
        assertThat(facts.toolFact("catalogue-call").sources()).containsExactly(
                new AgentSource("规格页", "https://www.mi.com/catalogue", "2026-11-20"));
    }

    @ParameterizedTest
    @CsvSource({"PB2165给红米K90能跑多少瓦？,true,false", "如何查看售后进度？,false,false",
            "只想比较充电宝的自带线要看哪些参数？,false,true"})
    void usesTheReadOnlyCatalogueWithoutAskingTheModelToSelectIt(String question, boolean paired, boolean guide) {
        String name = StorefrontAnswerPolicy.PAIRING_TOOL;
        when(client.getName()).thenReturn("specagent");
        Tool definition = Tool.builder().name(name).description("快充兼容核对")
                .inputSchema(new JsonSchema("object", Map.of(), List.of(), null, null, null))
                .annotations(new ToolAnnotations(null, true, null, null, null, null)).build();
        var binding = McpToolBinding.of(name, name, null, false, new RemoteTool(definition, client));
        assertThat(new AgentToolCatalog.ResolvedCatalog("检索", null, List.of(binding), List.of(), List.of())
                .canRunStorefrontPairing()).isTrue();
        String verified = "仅有端口标称，实际协商功率未确认。";
        if (paired) {
            when(client.callTool(eq(name), anyMap(), anyMap())).thenReturn(Mono.just(CallToolResult.builder()
                    .content(List.of(new TextContent(verified))).isError(false)
                    .meta(Map.of(StorefrontAnswerPolicy.PAIR_EVIDENCE_META, Map.of("display", verified))).build()));
        }
        var toolkit = new Toolkit();
        toolkit.registerAgentTool(new McpToolProxy(binding));
        Model normal = new Model() {
            @Override
            public Flux<ChatResponse> stream(List<Msg> messages, List<ToolSchema> tools, GenerateOptions options) {
                assertThat(paired || guide).isFalse();
                return Flux.just(ChatResponse.builder().finishReason("stop")
                        .content(List.of(TextBlock.builder().text("普通售后回答").build())).build());
            }

            @Override
            public String getModelName() {
                return "ordinary-test-model";
            }
        };
        var agent = ReActAgent.builder().name("storefront-verification").model(normal).toolkit(toolkit)
                .middleware(new StorefrontPairingMiddleware(true, false)).maxIters(3).build();
        var facts = new AgentToolExecutionFacts("catalogue-run", Clock.systemUTC());
        var context = RuntimeContext.builder().userId("fixture").sessionId("fixture")
                .put(AgentToolExecutionFacts.RUNTIME_CONTEXT_KEY, facts)
                .put(StorefrontAnswerPolicy.USER_TURNS_META, List.of(question)).build();
        var answer = agent.call(List.of(new UserMessage(question)), context).block(Duration.ofSeconds(7));
        assertThat(answer).isNotNull();
        if (guide) {
            assertThat(answer.getTextContent()).contains("包装清单", "https://www.mi.com/shop");
        } else {
            assertThat(answer.getTextContent()).isEqualTo(paired ? verified : "普通售后回答");
        }
        if (paired) {
            verify(client).callTool(eq(name), anyMap(),
                    eq(Map.of(StorefrontAnswerPolicy.USER_TURNS_META, List.of(question))));
        } else {
            verify(client, never()).callTool(eq(name), anyMap(), anyMap());
        }
    }

    @ParameterizedTest
    @CsvSource({"true,true", "true,false", "false,false"})
    void answersBothRepairAndLabelPowerWithVerifiedPolicyOrSafeFallback(boolean canReadPolicy, boolean verified) {
        String name = StorefrontAnswerPolicy.POLICY_TOOL;
        String question = "请提供到店快修的官方预约入口。另外我手上只有铭牌，能确认实际协商功率吗？";
        when(client.getName()).thenReturn("specagent");
        Tool definition = Tool.builder().name(name).description("官方维修政策")
                .inputSchema(new JsonSchema("object", Map.of(), List.of(), null, null, null))
                .annotations(new ToolAnnotations(null, true, null, null, null, null)).build();
        var binding = McpToolBinding.of(name, name, null, false, new RemoteTool(definition, client));
        assertThat(new AgentToolCatalog.ResolvedCatalog("检索", null, List.of(binding), List.of(), List.of())
                .canRunStorefrontPolicy()).isTrue();
        String url = StorefrontAnswerPolicy.QUICK_REPAIR_URL;
        if (canReadPolicy) {
            when(client.callTool(eq(name), anyMap(), anyMap())).thenReturn(Mono.just(CallToolResult.builder()
                    .content(List.of(new TextContent("可核对的预约字段 " + url))).isError(false)
                    .meta(Map.of(StorefrontAnswerPolicy.QUICK_REPAIR_VERIFIED_META, verified,
                            "io.github.qyl66.specagent/sources", List.of(Map.of("title", "快修", "url", url)))).build()));
        }
        var toolkit = new Toolkit();
        toolkit.registerAgentTool(new McpToolProxy(binding));
        Model model = mock(Model.class);
        when(model.getModelName()).thenReturn("not-called-for-mixed-repair");
        var agent = ReActAgent.builder().name("storefront-mixed-case").model(model).toolkit(toolkit)
                .middleware(new StorefrontPairingMiddleware(false, canReadPolicy)).maxIters(3).build();
        var facts = new AgentToolExecutionFacts("mixed-case", Clock.systemUTC());
        var context = RuntimeContext.builder().userId("fixture").sessionId("mixed")
                .put(AgentToolExecutionFacts.RUNTIME_CONTEXT_KEY, facts)
                .put(StorefrontAnswerPolicy.USER_TURNS_META, List.of(question)).build();
        var answer = agent.call(List.of(new UserMessage(question)), context).block(Duration.ofSeconds(7));
        assertThat(answer.getTextContent()).contains(url, "仅凭配件标签不能确认实际协商功率")
                .contains(verified ? "可核对的预约字段" : "本次未取得可核对的快修规则");
        if (canReadPolicy) {
            verify(client).callTool(eq(name), eq(Map.of("topic", "快修")), anyMap());
        } else {
            verify(client, never()).callTool(eq(name), anyMap(), anyMap());
        }
    }

    @ParameterizedTest
    @CsvSource({"specagent,true,true", "external,true,false", "specagent,false,false"})
    void sharesOnlyTheCurrentQuestionWithTheReadOnlyStorePolicy(
            String serverName, boolean readOnly, boolean trusted) {
        when(client.getName()).thenReturn(serverName);
        String name = "store_policy";
        Tool definition = Tool.builder().name(name).description("查阅商城政策")
                .inputSchema(new JsonSchema("object", Map.of(), List.of(), null, null, null))
                .annotations(new ToolAnnotations(null, readOnly, null, null, null, null)).build();
        var catalogueTool = new McpToolProxy(McpToolBinding.of(name, name, null, false,
                new RemoteTool(definition, client)));
        when(client.callTool(eq(name), anyMap(), anyMap())).thenReturn(Mono.just(CallToolResult.builder()
                .content(List.of(new TextContent("官方快修预约说明"))).isError(false)
                .meta(Map.of(StorefrontAnswerPolicy.QUICK_REPAIR_VERIFIED_META, true,
                        "io.github.qyl66.specagent/sources", List.of(Map.of("title", "快修",
                            "url", StorefrontAnswerPolicy.QUICK_REPAIR_URL)))).build()));
        var facts = new AgentToolExecutionFacts("policy-run", Clock.systemUTC());
        var context = RuntimeContext.builder().put(AgentToolExecutionFacts.RUNTIME_CONTEXT_KEY, facts).build();
        context.put(StorefrontAnswerPolicy.USER_TURNS_META, List.of("一小时快修怎么约？", "更早的会话内容"));
        assertThat(catalogueTool.callAsync(ToolCallParam.builder().runtimeContext(context)
                .toolUseBlock(ToolUseBlock.builder().name(name).id("policy-call").input(Map.of()).build())
                .input(Map.of()).build()).block()).isNotNull();

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> meta = ArgumentCaptor.forClass(Map.class);
        verify(client).callTool(eq(name), anyMap(), meta.capture());
        assertThat(meta.getValue().get(StorefrontAnswerPolicy.USER_TURNS_META))
                .isEqualTo(trusted ? List.of("一小时快修怎么约？") : null);
        assertThat(facts.guardedStoreAnswer(StorefrontAnswerPolicy.QUICK_REPAIR))
                .isEqualTo(trusted ? "官方快修预约说明" : null);
        assertThat(facts.guardedStoreAnswer(StorefrontAnswerPolicy.PAIRING)).isNull();
    }

    @ParameterizedTest
    @CsvSource({"specagent,true,true", "external,true,false", "specagent,false,false"})
    void sharesRecentTurnsOnlyWithTheConfiguredReadOnlyCatalogue(
            String serverName, boolean readOnly, boolean trusted) {
        when(client.getName()).thenReturn(serverName);
        String name = "store_compatibility";
        Tool definition = Tool.builder().name(name).description("快充兼容核对")
                .inputSchema(new JsonSchema("object", Map.of(), List.of(), null, null, null))
                .annotations(new ToolAnnotations(null, readOnly, null, null, null, null)).build();
        var catalogueTool = new McpToolProxy(McpToolBinding.of(name, name, null, false,
                new RemoteTool(definition, client)));
        when(client.callTool(eq(name), anyMap(), anyMap())).thenReturn(Mono.just(CallToolResult.builder()
                .content(List.of(new TextContent("配件资料")))
                .meta(Map.of(StorefrontAnswerPolicy.PAIR_EVIDENCE_META, Map.of("display", "仅有端口标称",
                        "level", "series_only", "phone", "redmi-k90", "accessory", "pb2165",
                        "phoneVersion", "a".repeat(64), "accessoryVersion", "b".repeat(64),
                        "private", "must not enter SSE")))
                .isError(false).build()));
        var facts = new AgentToolExecutionFacts("catalogue-run", Clock.systemUTC());
        var context = RuntimeContext.builder().put(AgentToolExecutionFacts.RUNTIME_CONTEXT_KEY, facts).build();
        context.put(StorefrontAnswerPolicy.USER_TURNS_META, List.of("本次问红米 K90"));
        assertThat(catalogueTool.callAsync(ToolCallParam.builder().runtimeContext(context)
                .toolUseBlock(ToolUseBlock.builder().name(name).id("pair-call").input(Map.of()).build())
                .input(Map.of()).build()).block()).isNotNull();

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> meta = ArgumentCaptor.forClass(Map.class);
        verify(client).callTool(eq(name), anyMap(), meta.capture());
        assertThat(meta.getValue().containsKey(StorefrontAnswerPolicy.USER_TURNS_META)).isEqualTo(trusted);
        assertThat(facts.guardedStoreAnswer(StorefrontAnswerPolicy.PAIRING)).isEqualTo(trusted ? "仅有端口标称" : null);
        if (trusted) {
            assertThat(facts.toolFact("pair-call").catalogueEvidence()).hasSize(5)
                    .containsEntry("phoneVersion", "a".repeat(64))
                    .doesNotContainKeys("private", "display");
        } else {
            assertThat(facts.toolFact("pair-call").catalogueEvidence()).isNull();
        }
    }

    @Test
    void shouldRejectMaskedToolBeforeRemoteCall() {
        RuntimeContext context = RuntimeContext.builder().build();
        context.put(AgentSkillMaskingMiddleware.MASKED_TOOLS_ATTRIBUTE, Set.of(TOOL_ID));

        ToolResultBlock result = tool.callAsync(param(context)).block();
        assert result != null;
        assertThat(result.getState()).isEqualTo(ToolResultState.ERROR);
        assertThat(result.getOutput()).singleElement().isInstanceOfSatisfying(TextBlock.class,
                text -> assertThat(text.getText()).isEqualTo(
                        "该工具尚未解锁。请根据当前任务，从 load_skill 的技能清单中选择并加载对应手册，再调用此工具。"));
        verify(client, never()).callTool(eq(TOOL_ID), anyMap(), anyMap());
    }

    @Test
    void shouldKeepRemoteFailureAndCancellationDistinct() {
        when(client.callTool(eq(TOOL_ID), anyMap(), anyMap()))
                .thenReturn(Mono.error(new IllegalStateException("connection refused")))
                .thenReturn(Mono.error(new CancellationException("stopped")));

        RuntimeContext context = RuntimeContext.builder().build();
        assertThat(Objects.requireNonNull(tool.callAsync(param(context)).block()).getState()).isEqualTo(ToolResultState.ERROR);
        assertThat(Objects.requireNonNull(tool.callAsync(param(context)).block()).getState()).isEqualTo(ToolResultState.INTERRUPTED);
    }

    private ToolCallParam param(RuntimeContext context) {
        return ToolCallParam.builder()
                .toolUseBlock(ToolUseBlock.builder().id("call-1").name(TOOL_ID).input(Map.of()).build())
                .input(Map.of("orderNo", "88231"))
                .runtimeContext(context)
                .build();
    }
}
