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

import cn.hutool.crypto.digest.DigestUtil;

import java.net.URI;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.regex.Pattern;

/** Bounded, document-grouped alternative for the knowledge-tool experiment. */
final class KnowledgeEvidencePreview {
    static final String EVIDENCE_RULES = "仅据资料支持的对象、条件和范围作答。"
            + "政策资料没有明确列出的机型、门店或故障项目需向官方核验。"
            + "项目演示数据没有官方政策、实时号源或服务承诺的效力。";
    private static final Pattern DOCUMENT = Pattern.compile("(?sm)^<content>\\R(.*?)^</content>[ \\t]*$");
    private static final Pattern URL = Pattern.compile("https?://[^\\s<>\"'）。，]+");
    private static final int MAX_DOCUMENTS = 4;
    private static final int MAX_DOCUMENT_CHARS = 1200;

    private KnowledgeEvidencePreview() {
    }

    static String render(String context) {
        var groups = DOCUMENT.matcher(context);
        StringBuilder evidence = new StringBuilder();
        int count = 0;
        while (count < MAX_DOCUMENTS && groups.find()) {
            String document = groups.group(1).strip();
            var links = URL.matcher(document);
            var publicLinks = new LinkedHashSet<String>();
            while (links.find() && publicLinks.size() < 3) {
                String publicSource = publicCatalogueUrl(links.group());
                if (publicSource != null) {
                    publicLinks.add(publicSource);
                }
            }
            String excerpt = URL.matcher(document).replaceAll("[见公开出处]").strip();
            if (excerpt.length() > MAX_DOCUMENT_CHARS) {
                int end = MAX_DOCUMENT_CHARS;
                if (Character.isHighSurrogate(excerpt.charAt(end - 1))) {
                    end--;
                }
                int boundary = excerpt.lastIndexOf('\n', end);
                excerpt = excerpt.substring(0, boundary > end / 2 ? boundary : end) + "\n[片段已截断]";
            }
            evidence.append("\n【片段 ").append(++count).append("】 内容 SHA-256 ")
                    .append(DigestUtil.sha256Hex(document)).append('\n').append(excerpt);
            if (!publicLinks.isEmpty()) {
                evidence.append("\n公开出处：").append(String.join(" 、 ", publicLinks));
            }
            evidence.append('\n');
        }
        if (count == 0) {
            return "没有取得可复核的分组知识片段。";
        }
        return "以下是本次检索片段。" + EVIDENCE_RULES
                + "资料中出现某个数值，不能保证该值适用于当前型号或端口。\n" + evidence;
    }

    private static String publicCatalogueUrl(String value) {
        try {
            URI uri = URI.create(value);
            String host = uri.getHost();
            if (!"https".equals(uri.getScheme()) || host == null || uri.getUserInfo() != null || uri.getPort() != -1) {
                return null;
            }
            host = host.toLowerCase(Locale.ROOT);
            if (!host.equals("mi.com") && !host.endsWith(".mi.com")) {
                return null;
            }
            return "https://" + host + uri.getRawPath();
        } catch (IllegalArgumentException invalid) {
            return null;
        }
    }
}
