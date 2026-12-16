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

package io.github.qyl66.specagent.agent.controller;

import io.github.qyl66.specagent.agent.config.AgentProperties;
import io.github.qyl66.specagent.agent.controller.vo.AgentMetaVO;
import io.github.qyl66.specagent.agent.service.AgentChatService;
import io.github.qyl66.specagent.rag.config.RAGDefaultProperties;
import io.github.qyl66.specagent.rag.controller.RAGChatController;
import io.github.qyl66.specagent.rag.service.RAGChatService;
import io.github.qyl66.specagent.agent.tool.AgentToolCatalog;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.WebApplicationContextRunner;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.EnableWebMvc;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class AgentMetaControllerTest {

    private AgentToolCatalog toolCatalog;
    private AgentMetaController controller;

    @BeforeEach
    void setUp() {
        toolCatalog = mock(AgentToolCatalog.class);
        AgentProperties properties = new AgentProperties();
        properties.getChat().setModel("qwen-max");
        controller = new AgentMetaController(properties, toolCatalog);
    }

    @Test
    void shouldNotClaimMcpToolsWhenNoneAvailable() {
        when(toolCatalog.mcpToolIds()).thenReturn(List.of());

        AgentMetaVO meta = controller.meta().getData();

        // 能力清单说有、mcpConfigured 说没有，两个字段各说各话
        assertThat(meta.capabilities()).containsExactly("react", "knowledge-base");
        assertThat(meta.mcpConfigured()).isFalse();
    }

    @Test
    void shouldClaimMcpToolsWhenAvailable() {
        when(toolCatalog.mcpToolIds()).thenReturn(List.of("store_catalog", "store_product"));

        AgentMetaVO meta = controller.meta().getData();

        assertThat(meta.capabilities()).containsExactly("react", "knowledge-base", "mcp-tools");
        assertThat(meta.mcpConfigured()).isTrue();
        assertThat(meta.mcpToolIds()).containsExactly("store_catalog", "store_product");
    }

    @Test
    void onlyAgentConfigurationRegistersTheAgentRoutesWhileKnowledgeRoutesRemainAvailable() {
        var runner = new WebApplicationContextRunner()
                .withUserConfiguration(Mvc.class, AgentMetaController.class, AgentChatController.class, RAGChatController.class)
                .withBean(AgentProperties.class, AgentProperties::new)
                .withBean(AgentToolCatalog.class, () -> toolCatalog)
                .withBean(AgentChatService.class, () -> mock(AgentChatService.class))
                .withBean(RAGChatService.class, () -> mock(RAGChatService.class))
                .withBean(RAGDefaultProperties.class, RAGDefaultProperties::new);
        for (String mode : List.of("agent", "workflow", "agnt", "")) {
            var configured = mode.isEmpty() ? runner : runner.withPropertyValues("ragent.engine.type=" + mode);
            configured.run(context -> {
                assertThat(context).hasNotFailed();
                var paths = context.getBean(RequestMappingHandlerMapping.class).getHandlerMethods().keySet().stream()
                        .flatMap(info -> info.getPatternValues().stream()).toList();
                assertThat(paths).contains("/rag/v3/chat");
                if (mode.equals("agent")) {
                    assertThat(paths).contains("/agent/v1/chat", "/agent/v1/meta");
                } else {
                    assertThat(paths).doesNotContain("/agent/v1/chat", "/agent/v1/meta");
                }
            });
        }
    }

    @Configuration(proxyBeanMethods = false)
    @EnableWebMvc
    static class Mvc {
    }
}
