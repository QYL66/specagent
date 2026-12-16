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
import io.github.qyl66.specagent.rag.core.guidance.GuidanceDecision;
import io.github.qyl66.specagent.rag.core.guidance.IntentGuidanceService;
import io.github.qyl66.specagent.rag.core.intent.IntentResolver;
import io.github.qyl66.specagent.rag.core.prompt.PromptContext;
import io.github.qyl66.specagent.rag.core.prompt.RAGPromptService;
import io.github.qyl66.specagent.rag.core.retrieval.RetrievalEngine;
import io.github.qyl66.specagent.rag.core.rewrite.QueryRewriteService;
import io.github.qyl66.specagent.rag.core.rewrite.RewriteResult;
import io.github.qyl66.specagent.rag.core.source.CitationContextEnricher;
import io.github.qyl66.specagent.rag.dto.RetrievalContext;
import io.github.qyl66.specagent.rag.dto.SubQuestionIntent;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.List;

/**
 * 知识检索门面：Agent 模式下 rag 对外的唯一检索窄口
 * 改写 -> KB 意图解析 -> 歧义引导 -> 多通道检索 -> KB_ANSWER 合成，返回可直接引用的答案文本
 * 引用/来源装配定死不走，与 rag.citation.enabled 无关
 * 不带任何会话历史：主 Agent 已消解过指代，合成阶段也只依据本次证据
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class KnowledgeSearchFacade {

    private static final String EMPTY_RESULT = "未在知识库中检索到与该问题相关的内容。";

    private final QueryRewriteService queryRewriteService;
    private final IntentResolver intentResolver;
    private final IntentGuidanceService guidanceService;
    private final RetrievalEngine retrievalEngine;
    private final CitationContextEnricher citationContextEnricher;
    private final RAGPromptService promptService;
    private final LLMService llmService;

    @Value("${rag.agent-knowledge.evidence-preview-enabled:false}")
    private boolean evidencePreviewEnabled;

    /**
     * 检索并合成答案，供主 Agent 的 search_knowledge 工具调用
     */
    public String search(String query) {
        // 不喂历史：主 Agent 手握完整对话，传进来的已是消解过、且被它有意收窄的查询
        RewriteResult rewriteResult = queryRewriteService.rewriteWithSplit(query, List.of());
        List<SubQuestionIntent> subIntents = intentResolver.resolve(rewriteResult, OrchestrationMode.AGENT);

        GuidanceDecision guidance = guidanceService.detectAmbiguity(
                rewriteResult.rewrittenQuestion(), subIntents);
        if (guidance.isPrompt()) {
            log.info("Agent 知识库检索命中歧义引导，跳过检索与答案合成, question={}",
                    rewriteResult.rewrittenQuestion());
            return guidance.getPrompt();
        }

        RetrievalContext retrievalCtx = retrievalEngine.retrieve(subIntents);
        if (!retrievalCtx.hasKb()) {
            return EMPTY_RESULT;
        }

        // 工具不渲染角标，但内部 docId 一定要抹掉，否则会随工具结果漏进主 Agent 的可见文本
        String kbContext = citationContextEnricher.stripDocIdAnchors(retrievalCtx.getKbContext());
        if (evidencePreviewEnabled) {
            return KnowledgeEvidencePreview.render(kbContext);
        }

        PromptContext promptContext = PromptContext.builder()
                .kbContext(kbContext)
                .kbIntents(intentResolver.mergeKbIntents(subIntents))
                .eligibleIntentIds(retrievalCtx.getEligibleIntentIds())
                .build();
        List<ChatMessage> messages = new ArrayList<>(promptService.buildStructuredMessages(
                promptContext, List.of(), rewriteResult.rewrittenQuestion(), rewriteResult.subQuestions(), false));
        if (!messages.isEmpty() && messages.get(0).getRole() == ChatMessage.Role.SYSTEM) {
            messages.set(0, ChatMessage.system(messages.get(0).getContent() + "\n\n" + KnowledgeEvidencePreview.EVIDENCE_RULES));
        } else {
            messages.add(0, ChatMessage.system(KnowledgeEvidencePreview.EVIDENCE_RULES));
        }

        return llmService.chat(ChatRequest.builder()
                .messages(messages)
                .temperature(0D)
                .topP(1D)
                .thinking(false)
                .build());
    }
}
