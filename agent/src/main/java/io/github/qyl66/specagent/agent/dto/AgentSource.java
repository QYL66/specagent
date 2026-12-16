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

package io.github.qyl66.specagent.agent.dto;

import java.net.URI;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** Official catalogue source carried outside the model's answer text. */
public record AgentSource(String title, String url, String checkedOn) {
    private static final String MCP_KEY = "io.github.qyl66.specagent/sources";

    public static List<AgentSource> fromMcpMeta(Map<String, Object> meta) {
        if (meta == null || !(meta.get(MCP_KEY) instanceof List<?> items)) {
            return List.of();
        }
        Map<String, AgentSource> sources = new LinkedHashMap<>();
        for (Object item : items.stream().limit(25).toList()) {
            if (item instanceof Map<?, ?> fields && fields.get("title") instanceof String title
                    && fields.get("url") instanceof String url && !title.isBlank() && title.length() <= 200
                    && isOfficialUrl(url)) {
                String checkedOn = fields.get("checkedOn") instanceof String date
                        && date.matches("\\d{4}-\\d{2}-\\d{2}") ? date : null;
                sources.putIfAbsent(url, new AgentSource(title.strip(), url, checkedOn));
            }
        }
        return List.copyOf(sources.values());
    }

    private static boolean isOfficialUrl(String url) {
        if (url.length() > 2048) {
            return false;
        }
        try {
            URI uri = URI.create(url);
            String host = uri.getHost();
            if (!"https".equalsIgnoreCase(uri.getScheme()) || host == null || uri.getRawUserInfo() != null
                    || (uri.getPort() != -1 && uri.getPort() != 443)) {
                return false;
            }
            host = host.toLowerCase(Locale.ROOT);
            return host.equals("mi.com") || host.endsWith(".mi.com");
        } catch (IllegalArgumentException e) {
            return false;
        }
    }
}
