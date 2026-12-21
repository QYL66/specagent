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
    private static final Pattern OUTPUT_FORMAT = Pattern.compile(
            "\\s*(?:一[份张段页版]|可(?:签字|打印|归档|留档)的?)?\\s*"
                    + "(?:(?:正式|书面|简明|核验|核对|验收|汇总)的?\\s*){0,3}"
                    + "(?:记录|报告|表格|清单|说明|表单|备注)(?=$|[\\s，,。！？!?；;：:、])");
    static final int USER_TURN_LIMIT = 6;
    private static final Pattern RETURN_TO_FIRST = Pattern.compile(
            "(?:还是|仍用|改回|换回|恢复为?|用回|回到|沿用)(?:是|用)?\\s*(?:第[一1](?:轮|次)|最初|一开始|起初|开头)"
                    + "(?:(?:提到|说过|说的)的?)?的?(?:那[个款部台])?(?<slot>手机|机型|充电宝|充电器|配件)?");
    private static final Pattern CLAUSE = Pattern.compile("[，,。！？；;：:]");
    private static final Pattern NEGATED_RETURN = Pattern.compile("(?:不|不要|不用|不必|不是要|不打算|别)\\s*$");
    private static final Pattern PHONE_SLOT = Pattern.compile("手机|机型");
    private static final Pattern ACCESSORY_SLOT = Pattern.compile("充电宝|充电器|配件");
    private static final String CHANGE_QUALIFIERS = "\\s*(?:(?:现在|实际|已经|刚刚|最终|最后|本次|这次|已|刚|先)\\s*)*$";
    private static final Pattern PHONE_CHANGE = Pattern.compile("(?:手机(?:的)?(?:型号|机型)?|机型)" + CHANGE_QUALIFIERS);
    private static final Pattern ACCESSORY_CHANGE = Pattern.compile(
            "(?:(?:充电宝|充电器|配件)(?:的)?(?:型号)?)" + CHANGE_QUALIFIERS);
    private static final Pattern EXPLICIT_ACCESSORY_CARRY = Pattern.compile(
            "(?:配件|充电宝|充电器)(?:这边|方面)?(?:还是|仍是|仍用|沿用|继续用|继续使用)(?:上一[轮次]|前一轮|之前|前面|刚才|原先)(?:的)?(?:那[个款台])?");
    private static final Pattern DENIED_ACCESSORY_CARRY = Pattern.compile(
            "(?:配件|充电宝|充电器).{0,5}(?:不沿用|不再用|不要用|不用|别用)|不(?:再|要)?(?:是|用|沿用)(?:之前|前面|刚才|上一[轮次])");
    private static final Pattern ACCESSORY_SKU = Pattern.compile("[a-z]{2,6}\\d+[a-z]*");

    private StorePairMentions() {
    }

    static Entry resolve(List<String> newestFirst, List<Entry> entries, List<Entry> otherEntries) {
        Pattern changeTarget = isPhone(entries) ? PHONE_CHANGE : ACCESSORY_CHANGE;
        for (int index = 0; index < newestFirst.size(); index++) {
            String utterance = Normalizer.normalize(newestFirst.get(index), Normalizer.Form.NFKC);
            var correction = CORRECTION.matcher(utterance);
            int firstCorrection = -1;
            int slotCorrection = -1;
            while (correction.find()) {
                int end = correction.end();
                // Asking for a different document format leaves the named products in scope.
                if (("改成".equals(correction.group()) || "换成".equals(correction.group()))
                        && OUTPUT_FORMAT.matcher(utterance).region(end, utterance.length()).lookingAt()) {
                    continue;
                }
                if (firstCorrection < 0) {
                    firstCorrection = end;
                }
                var boundary = CLAUSE.matcher(utterance);
                int clauseEnd = boundary.find(end) ? boundary.start() : utterance.length();
                if (changeTarget.matcher(utterance).region(0, correction.start()).find()
                        || !mentions(utterance.substring(end, clauseEnd), entries).isEmpty()) {
                    slotCorrection = end;
                }
            }
            var reference = RETURN_TO_FIRST.matcher(utterance);
            while (reference.find()) {
                String clause = utterance.substring(0, reference.start());
                String[] clauses = CLAUSE.split(clause, -1);
                String localPrefix = clauses[clauses.length - 1];
                if (reference.start() < slotCorrection || NEGATED_RETURN.matcher(localPrefix).find()) {
                    continue;
                }
                String explicitSlot = reference.group("slot");
                if (explicitSlot == null) {
                    explicitSlot = localPrefix;
                }
                boolean phone = PHONE_SLOT.matcher(explicitSlot).find();
                boolean accessory = ACCESSORY_SLOT.matcher(explicitSlot).find();
                if (!phone && !accessory) {
                    phone = reference.group().contains("那部");
                    if (!phone) {
                        int mentionStart = firstCorrection >= 0 && firstCorrection < reference.start() ? firstCorrection : 0;
                        String discarded = clause.substring(mentionStart);
                        phone = slotMentioned(discarded, entries, otherEntries, "phone");
                        accessory = slotMentioned(discarded, entries, otherEntries, "accessory");
                    }
                }
                if (phone == accessory) {
                    return null;
                }
                if (isPhone(entries) == phone) {
                    if (RESET_SCOPE.matcher(utterance).find()) {
                        return null;
                    }
                    return firstInScope(newestFirst, index, entries);
                }
            }
            int offset = slotCorrection >= 0 ? slotCorrection : Math.max(0, firstCorrection);
            List<Mention> matches = mentions(utterance.substring(offset), entries);
            if (!matches.isEmpty()) {
                return onlyUnambiguousEntry(matches);
            }
            // An explicit replacement with no catalogue match leaves this slot unresolved.
            if (slotCorrection >= 0) {
                return null;
            }
            if (RESET_SCOPE.matcher(utterance).find() && (isPhone(entries)
                    || !EXPLICIT_ACCESSORY_CARRY.matcher(utterance).find()
                    || DENIED_ACCESSORY_CARRY.matcher(utterance).find())) {
                return null;
            }
        }
        return null;
    }

    private static boolean isPhone(List<Entry> entries) {
        return !entries.isEmpty() && "phone".equals(entries.get(0).kind());
    }

    private static boolean slotMentioned(String clause, List<Entry> entries, List<Entry> otherEntries, String kind) {
        List<Entry> slot = isPhone(entries) == "phone".equals(kind) ? entries : otherEntries;
        return !mentions(clause, slot).isEmpty();
    }

    private static Entry firstInScope(List<String> newestFirst, int referenceIndex, List<Entry> entries) {
        int oldest = newestFirst.size() - 1;
        String scopeStart = null;
        for (int index = referenceIndex + 1; index < newestFirst.size(); index++) {
            var reset = RESET_SCOPE.matcher(newestFirst.get(index));
            if (reset.find()) {
                oldest = index;
                scopeStart = newestFirst.get(index).substring(reset.end());
                break;
            }
        }
        // A full recent-turn window may have omitted the real first selection.
        if (scopeStart == null && newestFirst.size() >= USER_TURN_LIMIT) {
            return null;
        }
        for (int index = oldest; index > referenceIndex; index--) {
            String turn = index == oldest && scopeStart != null ? scopeStart : newestFirst.get(index);
            List<Mention> found = mentions(turn, entries);
            if (!found.isEmpty()) {
                return onlyUnambiguousEntry(found);
            }
        }
        return null;
    }

    private static List<Mention> mentions(String utterance, List<Entry> entries) {
        String original = Normalizer.normalize(utterance, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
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
        return matches;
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
