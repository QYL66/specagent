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

import io.agentscope.core.agent.Agent;
import io.agentscope.core.agent.RuntimeContext;
import io.agentscope.core.event.AgentEvent;
import io.agentscope.core.message.Msg;
import io.agentscope.core.message.TextBlock;
import io.agentscope.core.message.ToolUseBlock;
import io.agentscope.core.middleware.MiddlewareBase;
import io.agentscope.core.middleware.ModelCallInput;
import io.agentscope.core.model.ChatResponse;
import io.agentscope.core.model.GenerateOptions;
import io.agentscope.core.model.Model;
import io.agentscope.core.model.ToolSchema;
import reactor.core.publisher.Flux;

import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.Function;

/** Runs guarded charging lookups through the ordinary tool and event lifecycle. */
public final class StorefrontPairingMiddleware implements MiddlewareBase {
    private static final String LOOKUP_STARTED = StorefrontPairingMiddleware.class.getName() + ".lookupStarted";

    @Override
    public Flux<AgentEvent> onModelCall(Agent agent, RuntimeContext context, ModelCallInput input,
                                       Function<ModelCallInput, Flux<AgentEvent>> next) {
        List<String> turns = context == null ? null : context.get(StorefrontAnswerPolicy.USER_TURNS_META);
        AgentToolExecutionFacts facts = context == null ? null : AgentToolExecutionFacts.from(context);
        String tool = StorefrontAnswerPolicy.PAIRING_TOOL;
        if (turns == null || facts == null || StorefrontAnswerPolicy.detect(turns) != StorefrontAnswerPolicy.PAIRING
                || input.tools().stream().noneMatch(schema -> tool.equals(schema.getName()))) {
            return next.apply(input);
        }

        ChatResponse response;
        if (Boolean.TRUE.equals(context.get(LOOKUP_STARTED))) {
            String answer = StorefrontAnswerPolicy.PAIRING.safeAnswer(
                    facts.guardedStoreAnswer(StorefrontAnswerPolicy.PAIRING), null, turns.get(0));
            response = ChatResponse.builder().finishReason("stop")
                    .content(List.of(TextBlock.builder().text(answer).build())).build();
        } else {
            context.put(LOOKUP_STARTED, true);
            // The trusted MCP uses server-supplied recent user turns to resolve both arguments.
            ToolUseBlock lookup = ToolUseBlock.builder().id("catalogue-" + UUID.randomUUID()).name(tool)
                    .input(Map.of("model", "", "accessory", "")).content("{\"model\":\"\",\"accessory\":\"\"}").build();
            response = ChatResponse.builder().finishReason("tool_calls").content(List.of(lookup)).build();
        }
        return next.apply(new ModelCallInput(input.messages(), input.tools(), input.options(), new CatalogueResponse(response)));
    }

    private record CatalogueResponse(ChatResponse response) implements Model {
        @Override
        public String getModelName() {
            return "storefront-catalogue";
        }

        @Override
        public Flux<ChatResponse> stream(List<Msg> messages, List<ToolSchema> tools, GenerateOptions options) {
            return Flux.just(response);
        }
    }
}
