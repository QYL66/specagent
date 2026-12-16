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

package io.github.qyl66.specagent.rag.service;

import io.github.qyl66.specagent.rag.config.OrchestrationMode;
import io.github.qyl66.specagent.framework.convention.ChatMessage;
import io.github.qyl66.specagent.framework.convention.ChatRequest;
import io.github.qyl66.specagent.infra.chat.LLMService;
import io.github.qyl66.specagent.rag.config.RAGConfigProperties;
import io.github.qyl66.specagent.rag.core.guidance.GuidanceDecision;
import io.github.qyl66.specagent.rag.core.guidance.IntentGuidanceService;
import io.github.qyl66.specagent.rag.core.intent.IntentNode;
import io.github.qyl66.specagent.rag.core.intent.IntentResolver;
import io.github.qyl66.specagent.rag.core.intent.NodeScore;
import io.github.qyl66.specagent.rag.core.prompt.PromptContext;
import io.github.qyl66.specagent.rag.core.prompt.RAGPromptService;
import io.github.qyl66.specagent.rag.core.retrieval.RetrievalEngine;
import io.github.qyl66.specagent.rag.core.rewrite.QueryRewriteService;
import io.github.qyl66.specagent.rag.core.rewrite.RewriteResult;
import io.github.qyl66.specagent.rag.core.source.CitationContextEnricher;
import io.github.qyl66.specagent.rag.dto.RetrievalContext;
import io.github.qyl66.specagent.rag.dto.SubQuestionIntent;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.ArgumentCaptor;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.support.PropertySourcesPlaceholderConfigurer;
import org.springframework.test.context.support.TestPropertySourceUtils;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 门面契约：内部 docId 不得随工具结果外泄，近期轮次要喂到改写
 */
class KnowledgeSearchFacadeTest {

    private static final String QUESTION = "报销标准是多少";
    private static final String KB_CONTEXT = """
            <content data-ragent-doc-id="doc-a">
            差旅报销上限 800 元
            </content>
            """;

    private final QueryRewriteService queryRewriteService = mock(QueryRewriteService.class);
    private final IntentResolver intentResolver = mock(IntentResolver.class);
    private final IntentGuidanceService guidanceService = mock(IntentGuidanceService.class);
    private final RetrievalEngine retrievalEngine = mock(RetrievalEngine.class);
    private final RAGPromptService promptService = mock(RAGPromptService.class);
    private final LLMService llmService = mock(LLMService.class);

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void bindsTheEvidencePreviewSwitchFromSpringConfiguration(boolean enabled) {
        try (var context = new AnnotationConfigApplicationContext()) {
            if (enabled) {
                TestPropertySourceUtils.addInlinedPropertiesToEnvironment(context,
                        "rag.agent-knowledge.evidence-preview-enabled=true");
            }
            context.registerBean(PropertySourcesPlaceholderConfigurer.class);
            context.registerBean(KnowledgeSearchFacade.class, () -> facade(false));
            context.refresh();
            var search = context.getBean(KnowledgeSearchFacade.class);
            assertEquals(enabled, ReflectionTestUtils.getField(search, "evidencePreviewEnabled"));
        }
    }

    /**
     * 引用开关开着也不能漏：门面这条路不装配来源，锚点只能被抹掉不能被翻译成编号
     */
    @Test
    void removesInternalDocumentIdsBeforeHandingContextToModel() {
        KnowledgeSearchFacade facade = facade(true);
        stubRetrievalHit();

        facade.search(QUESTION);

        String kbContext = capturePromptContext().getKbContext();
        assertFalse(kbContext.contains("data-ragent-doc-id"), "内部文档 ID 不得进入模型可见文本");
        assertFalse(kbContext.contains("ref="), "门面无来源编号，不得注入角标");
        assertTrue(kbContext.contains("差旅报销上限 800 元"), "正文不应被改写规则误伤");
    }

    /**
     * 改写与合成两端都不带历史
     * <p>
     * 主 Agent 传进来的已是消解过、且被它有意收窄的查询，再喂历史会让改写拿上一轮的
     * 实体把它反向补全，产出看着合理却检索错的问题
     */
    @Test
    void passesNoHistoryToRewriteNorSynthesis() {
        KnowledgeSearchFacade facade = facade(false);
        stubRetrievalHit();

        facade.search("它的上限是多少");

        ArgumentCaptor<List<ChatMessage>> rewriteHistory = ArgumentCaptor.forClass(List.class);
        verify(queryRewriteService).rewriteWithSplit(anyString(), rewriteHistory.capture());
        assertTrue(rewriteHistory.getValue().isEmpty(), "改写阶段不得拿到会话历史");

        ArgumentCaptor<List<ChatMessage>> promptHistory = ArgumentCaptor.forClass(List.class);
        verify(promptService).buildStructuredMessages(
                any(PromptContext.class), promptHistory.capture(), anyString(), anyList(), anyBoolean());
        assertTrue(promptHistory.getValue().isEmpty(), "合成阶段只依据本次证据");
    }

    /**
     * 零 KB 意图不是「没得查」而是「不知道查哪」：子问题须原样下传，由作用域解析器回落全局检索
     * <p>
     * 逐子问题各判各的，与 v1 管线同构：一个子问题蒙中意图，不该让其余子问题连库都进不去
     */
    @Test
    void keepsIntentlessSubQuestionsSoScopeResolverCanFallBackToGlobal() {
        KnowledgeSearchFacade facade = facade(false);
        NodeScore kbNode = NodeScore.builder()
                .node(IntentNode.builder().id("kb-1").build())
                .score(1.0D)
                .build();
        when(queryRewriteService.rewriteWithSplit(anyString(), anyList()))
                .thenReturn(new RewriteResult(QUESTION, List.of("报销标准是多少", "公司福利有哪些")));
        when(intentResolver.resolve(any(RewriteResult.class), eq(OrchestrationMode.AGENT))).thenReturn(List.of(
                new SubQuestionIntent("报销标准是多少", List.of(kbNode)),
                new SubQuestionIntent("公司福利有哪些", List.of())
        ));
        when(intentResolver.mergeKbIntents(anyList())).thenReturn(List.of(kbNode));
        when(retrievalEngine.retrieve(anyList()))
                .thenReturn(RetrievalContext.builder().kbContext(KB_CONTEXT).build());
        when(promptService.buildStructuredMessages(
                any(PromptContext.class), anyList(), anyString(), anyList(), anyBoolean()))
                .thenReturn(List.of());
        when(llmService.chat(any())).thenReturn("答案");

        facade.search(QUESTION);

        ArgumentCaptor<List<SubQuestionIntent>> retrieved = ArgumentCaptor.forClass(List.class);
        verify(retrievalEngine).retrieve(retrieved.capture());
        assertEquals(List.of("报销标准是多少", "公司福利有哪些"),
                retrieved.getValue().stream().map(SubQuestionIntent::subQuestion).toList(),
                "零意图子问题不得在门面被丢弃");
    }

    @Test
    void returnsGuidanceWithoutRetrievalOrAnswerSynthesisWhenQuestionIsAmbiguous() {
        KnowledgeSearchFacade facade = facade(false);
        NodeScore oaSecurity = NodeScore.builder()
                .node(IntentNode.builder().id("oa-security").name("数据安全").build())
                .score(0.62D)
                .build();
        NodeScore insuranceSecurity = NodeScore.builder()
                .node(IntentNode.builder().id("insurance-security").name("数据安全").build())
                .score(0.60D)
                .build();
        List<SubQuestionIntent> subIntents = List.of(
                new SubQuestionIntent(QUESTION, List.of(oaSecurity, insuranceSecurity)));
        String prompt = "关于数据安全，请选择 OA 系统或保险系统";
        when(queryRewriteService.rewriteWithSplit(anyString(), anyList()))
                .thenReturn(new RewriteResult(QUESTION, List.of(QUESTION)));
        when(intentResolver.resolve(any(RewriteResult.class), eq(OrchestrationMode.AGENT))).thenReturn(subIntents);
        when(guidanceService.detectAmbiguity(QUESTION, subIntents))
                .thenReturn(GuidanceDecision.prompt(prompt));

        String result = facade.search(QUESTION);

        assertEquals(prompt, result);
        verify(retrievalEngine, never()).retrieve(anyList());
        verify(promptService, never()).buildStructuredMessages(
                any(PromptContext.class), anyList(), anyString(), anyList(), anyBoolean());
        verify(llmService, never()).chat(any());
    }

    @Test
    void comparesSameRetrievedDocumentsWithAndWithoutInnerAnswerSynthesis() {
        KnowledgeSearchFacade facade = facade(false);
        stubRetrievalHit();
        String selected = """
                <content data-ragent-doc-id="internal-current">
                <doc_name>合成快充 2026-05-02</doc_name>
                X-Pro 的组合标称 199 W；X Pro 只核实过特定接口，实际功率待核实。
                https://www.mi.com/demo/specs?private_fixture=strip
                </content>
                <content data-ragent-doc-id="internal-other">
                <doc_name>合成快充 2026-05-01</doc_name>
                普通款不能代替 Pro。%s
                https://private.example.test/hidden?token=fixture
                </content>
                """.formatted("长".repeat(1800));
        when(retrievalEngine.retrieve(anyList())).thenReturn(RetrievalContext.builder().kbContext(selected).build());
        when(llmService.chat(any())).thenReturn("只返回了合成数值。");
        assertEquals("只返回了合成数值。", facade.search(QUESTION));
        assertTrue(capturePromptContext().getKbContext().contains("实际功率待核实"));
        ArgumentCaptor<ChatRequest> request = ArgumentCaptor.forClass(ChatRequest.class);
        verify(llmService).chat(request.capture());
        assertEquals(ChatMessage.Role.SYSTEM, request.getValue().getMessages().get(0).getRole());
        assertTrue(request.getValue().getMessages().get(0).getContent().contains("项目演示数据没有官方政策"));

        ReflectionTestUtils.setField(facade, "evidencePreviewEnabled", true);
        String evidence = facade.search(QUESTION);
        assertTrue(evidence.contains("2026-05-02") && evidence.contains("2026-05-01"));
        assertTrue(evidence.contains("实际功率待核实") && evidence.contains("不能代替 Pro"));
        assertTrue(evidence.contains("故障项目需向官方核验"));
        assertTrue(evidence.contains("https://www.mi.com/demo/specs") && evidence.contains("[片段已截断]"));
        assertFalse(evidence.contains("internal-current") || evidence.contains("internal-other"));
        assertFalse(evidence.contains("private_fixture") || evidence.contains("private.example.test"));
        verify(retrievalEngine, times(2)).retrieve(anyList());
        verify(llmService, times(1)).chat(any());
    }

    private KnowledgeSearchFacade facade(boolean citationEnabled) {
        RAGConfigProperties properties = new RAGConfigProperties();
        properties.setCitationEnabled(citationEnabled);
        when(guidanceService.detectAmbiguity(anyString(), anyList())).thenReturn(GuidanceDecision.none());
        return new KnowledgeSearchFacade(queryRewriteService, intentResolver, guidanceService, retrievalEngine,
                new CitationContextEnricher(properties), promptService, llmService);
    }

    private void stubRetrievalHit() {
        NodeScore kbNode = NodeScore.builder()
                .node(IntentNode.builder().id("kb-1").build())
                .score(1.0D)
                .build();
        when(queryRewriteService.rewriteWithSplit(anyString(), anyList()))
                .thenReturn(new RewriteResult(QUESTION, List.of(QUESTION)));
        when(intentResolver.resolve(any(RewriteResult.class), eq(OrchestrationMode.AGENT)))
                .thenReturn(List.of(new SubQuestionIntent(QUESTION, List.of(kbNode))));
        when(intentResolver.mergeKbIntents(anyList())).thenReturn(List.of(kbNode));
        when(retrievalEngine.retrieve(anyList()))
                .thenReturn(RetrievalContext.builder().kbContext(KB_CONTEXT).build());
        when(promptService.buildStructuredMessages(
                any(PromptContext.class), anyList(), anyString(), anyList(), anyBoolean()))
                .thenReturn(List.of());
        when(llmService.chat(any())).thenReturn("差旅报销上限 800 元");
    }

    private PromptContext capturePromptContext() {
        ArgumentCaptor<PromptContext> captor = ArgumentCaptor.forClass(PromptContext.class);
        verify(promptService).buildStructuredMessages(
                captor.capture(), anyList(), anyString(), anyList(), anyBoolean());
        return captor.getValue();
    }
}
