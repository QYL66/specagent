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

package io.github.qyl66.specagent.agent.memory;

import io.agentscope.core.agent.RuntimeContext;
import io.agentscope.core.message.Msg;
import io.agentscope.core.message.MsgRole;
import io.agentscope.core.message.UserMessage;
import io.agentscope.core.middleware.ReasoningInput;
import org.junit.jupiter.api.Test;
import reactor.core.publisher.Flux;

import java.util.List;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;

class AgentUserMemoryMiddlewareTest {
    private static final String HISTORICAL_PHONE = "用户之前使用小米 15 Pro";
    private final AgentUserMemoryMiddleware middleware =
            new AgentUserMemoryMiddleware(mock(AgentMemoryRepository.class));

    @Test
    void keepsAllTenClarificationQuestionsFreeOfCrossSessionMemory() {
        List<String> questions = List.of(
                "PB2165我的手机能跑120瓦不？", "这块两万165W的我用能满速吗？",
                "我拿小米90W套装就能一直充到90吗？", "PLM11ZM给我这台能不能一直跑10瓦？",
                "米17普通款用个车充，能跑100W吗？", "17U配手里那个磁吸无线充可以满多少？",
                "我这个小米50W无线充能直接满50吗？", "红米Note17普通版连我那个充电宝能不能满速？",
                "20000自带线67瓦的充电宝能给我的手机满67W吗？", "我的米15pro能从这块充电宝吃多少功率？");
        for (String question : questions) {
            var userTurn = new UserMessage(question);
            assertThat(reasoningMessages(List.of(userTurn))).as(question).containsExactly(userTurn);
        }
    }

    @Test
    void preservesSameConversationModelAndKeepsMemoryAvailableForAnUnrelatedQuestion() {
        var opening = new UserMessage("PB2165可以跑多少瓦？");
        var followUp = new UserMessage("红米 K90 普通版");
        assertThat(reasoningMessages(List.of(opening, followUp))).containsExactly(opening, followUp);

        var summary = Msg.builder().name("__compaction_summary__").role(MsgRole.USER)
                .textContent("之前谈过充电宝。").build();
        var freshQuestion = new UserMessage("按之前的偏好推荐拍照手机");
        assertThat(reasoningMessages(List.of(summary, opening, followUp, freshQuestion)))
                .extracting(Msg::getTextContent)
                .anySatisfy(text -> assertThat(text).contains(HISTORICAL_PHONE));
    }

    @Test
    void keepsAnExplicitConversationRecapFreeOfCrossConversationMemory() {
        var summary = Msg.builder().name("__compaction_summary__").role(MsgRole.USER)
                .textContent("本次设备已更正为 REDMI K90 Pro Max。已撤回领券需求。").build();
        var recap = new UserMessage("只回顾这次会话，后来更正的当前设备是哪款？");
        assertThat(reasoningMessages(List.of(summary, recap))).containsExactly(summary, recap);
    }

    private List<Msg> reasoningMessages(List<Msg> messages) {
        var runtime = RuntimeContext.builder().userId("user-1")
                .put(AgentUserMemoryMiddleware.SNAPSHOT_KEY, new AgentMemorySnapshot(
                        List.of(new AgentMemoryItem("saved-phone", HISTORICAL_PHONE, null, null))))
                .build();
        var captured = new AtomicReference<ReasoningInput>();
        middleware.onReasoning(null, runtime, new ReasoningInput(messages, List.of(), null), input -> {
            captured.set(input);
            return Flux.empty();
        }).blockLast();
        return captured.get().messages();
    }
}
