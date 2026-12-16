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

import io.github.qyl66.specagent.mcp.store.StoreCatalog.Entry;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;

/** Resolves current-conversation user mentions using the catalogue, independently of model arguments. */
final class StorePairMentions {
    private static final Pattern RESET_SCOPE = Pattern.compile(
            "帮(?:同事|朋友|家人)|替(?:别人|朋友|同事)|给(?:我爸|我妈|同事|朋友)|另一个人|换一组|换个(?:问题|搭配)|上一组不算");
    private static final Pattern CORRECTION = Pattern.compile("不是.+?(?:而是|[，,]是)|原来是.+?(?:现在是|改成)|改用|改成|换成");
    private static final Pattern ACCESSORY_SKU = Pattern.compile("[a-z]{2,6}\\d+[a-z]*");

    private StorePairMentions() {
    }

    static Entry resolve(List<String> newestFirst, List<Entry> entries) {
        for (String utterance : newestFirst) {
            var correction = CORRECTION.matcher(utterance);
            int offset = correction.find() ? correction.end() : 0;
            String original = Normalizer.normalize(utterance.substring(offset), Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
            String text = StoreCatalog.normalize(original);
            List<Mention> matches = new ArrayList<>();
            for (Entry entry : entries) {
                for (String alias : aliases(entry)) {
                    String name = StoreCatalog.normalize(alias);
                    if (name.length() < 2) {
                        continue;
                    }
                    var matcher = Pattern.compile("(?<![a-z0-9])" + Pattern.quote(name) + "(?![a-z0-9])").matcher(text);
                    while (matcher.find()) {
                        matches.add(new Mention(entry, matcher.start(), matcher.end(),
                                text.startsWith("系列", matcher.end()) || text.startsWith("全系", matcher.end())));
                    }
                    if ("accessory".equals(entry.kind()) && ACCESSORY_SKU.matcher(alias.toLowerCase(Locale.ROOT)).matches()) {
                        // Preserve the separator between a numeric specification and a following exact SKU.
                        var exact = Pattern.compile("(?<![a-z0-9])" + Pattern.quote(name) + "(?![a-z0-9])").matcher(original);
                        while (exact.find()) {
                            int start = StoreCatalog.normalize(original.substring(0, exact.start())).length();
                            int end = start + name.length();
                            matches.add(new Mention(entry, start, end,
                                    text.startsWith("系列", end) || text.startsWith("全系", end)));
                        }
                    }
                }
            }
            if (!matches.isEmpty()) {
                return onlyUnambiguousEntry(matches);
            }
            if (RESET_SCOPE.matcher(utterance).find()) {
                return null;
            }
        }
        return null;
    }

    private static Set<String> aliases(Entry entry) {
        Set<String> aliases = new LinkedHashSet<>(List.of(entry.id(), entry.name()));
        entry.details().path("aliases").forEach(alias -> aliases.add(alias.asText()));
        if ("phone".equals(entry.kind())) {
            List<String> shortened = aliases.stream().filter(alias -> alias.startsWith("小米"))
                    .map(alias -> alias.substring(1)).toList();
            aliases.addAll(shortened);
        } else if ("accessory".equals(entry.kind()) && entry.name().contains("充电宝")
                && entry.name().matches("(?i).*\\d{4,}.*\\d\\s*w.*")) {
            aliases.add(entry.name().replace("充电宝", ""));
        }
        return aliases;
    }

    private static Entry onlyUnambiguousEntry(List<Mention> matches) {
        matches.sort(Comparator.comparingInt(Mention::start)
                .thenComparing(Comparator.comparingInt(Mention::end).reversed()));
        Set<Entry> found = new LinkedHashSet<>();
        int end = -1;
        for (Mention match : matches) {
            if (match.start() < end && match.end() != end) {
                continue;
            }
            if (match.series()) {
                return null;
            }
            found.add(match.entry());
            end = match.end();
        }
        return found.size() == 1 ? found.iterator().next() : null;
    }

    private record Mention(Entry entry, int start, int end, boolean series) {
    }
}
