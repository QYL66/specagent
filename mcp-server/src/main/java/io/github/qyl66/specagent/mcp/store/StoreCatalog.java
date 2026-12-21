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

import cn.hutool.crypto.digest.DigestUtil;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.math.BigDecimal;
import java.sql.SQLException;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Pattern;

@Component
class StoreCatalog {
    private static final Pattern SCREEN_DIAGONAL = Pattern.compile("^([0-9]{1,2}(?:\\.[0-9]{1,3})?)\\s*英寸");
    private static final BigDecimal CENTIMETERS_PER_INCH = new BigDecimal("2.54");
    private final JdbcTemplate jdbc;
    private final ObjectMapper json = new ObjectMapper();

    StoreCatalog(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    List<Entry> entries(String kind) {
        return jdbc.query("""
                SELECT id, kind, name, series, source_url, checked_on, details
                FROM store_catalog WHERE kind = ? ORDER BY name, id
                """, (row, index) -> {
            try {
                return new Entry(row.getString("id"), row.getString("kind"), row.getString("name"),
                        row.getString("series"), row.getString("source_url"), row.getString("checked_on"),
                        json.readTree(row.getString("details")));
            } catch (IOException e) {
                throw new SQLException("Invalid catalogue record", e);
            }
        }, kind);
    }

    Entry require(String kind, String input) {
        String key = normalize(input);
        if (key.isEmpty()) {
            throw new IllegalArgumentException("请提供具体型号或名称。");
        }
        List<Entry> candidates = entries(kind);
        List<Entry> matched = candidates.stream().filter(entry -> entry.matches(key)).toList();
        if (matched.isEmpty() && (kind.equals("policy") || kind.equals("fault"))) {
            // Tool arguments can retain qualifiers from a natural-language question.
            matched = candidates.stream().filter(entry -> entry.mentionedIn(key)).toList();
        }
        if (matched.size() == 1) {
            return matched.get(0);
        }
        if (matched.isEmpty()) {
            matched = candidates.stream().filter(entry -> normalize(entry.name()).contains(key)
                    || normalize(entry.series()).equals(key) || normalize(entry.id()).startsWith(key)).toList();
        }
        List<String> options = matched.stream().map(Entry::name).distinct().limit(8).toList();
        if (!options.isEmpty()) {
            throw new IllegalArgumentException("请确认具体型号或类别：" + String.join("、", options));
        }
        throw new IllegalArgumentException("目录中未找到该条目，请核对官方名称。");
    }

    CatalogueAnswer search(String kind, String keyword) {
        String key = normalize(keyword);
        List<Entry> matches = entries(kind).stream()
                .filter(entry -> key.isEmpty() || normalize(entry.name()).contains(key)
                        || normalize(entry.series()).contains(key)
                        || normalize(entry.id()).contains(key)
                        || entry.details().path("aliases").valueStream()
                                .anyMatch(alias -> normalize(alias.asText()).contains(key)))
                .toList();
        Source official = new Source("小米商城", "https://www.mi.com/shop", null);
        if (matches.isEmpty()) {
            return new CatalogueAnswer("目录快照中没有匹配的商品。可换一个型号、别名或系列，或查看"
                    + official.link() + "。", List.of(official));
        }
        List<Source> sources = new ArrayList<>(matches.stream().limit(10).map(Entry::source).toList());
        String listing = String.join("\n", sources.stream().map(source -> "- " + source.link()).toList());
        sources.add(official);
        return new CatalogueAnswer("中国大陆目录快照，共匹配 " + matches.size() + " 条，按名称列出最多 10 条。\n"
                + listing + "\n实时上新、价格和库存请查阅" + official.link() + "。", sources);
    }

    CatalogueAnswer compare(String first, String second) {
        Entry left = require("phone", first);
        Entry right = require("phone", second);
        if (left.id().equals(right.id())) {
            throw new IllegalArgumentException("请提供两款不同的机型。");
        }
        var table = new StringBuilder("| 规格 | ").append(left.name()).append(" | ").append(right.name())
                .append(" |\n| --- | --- | --- |\n");
        for (String key : List.of("屏幕", "芯片", "电池", "有线充电", "无线充电", "快充协议", "扬声器", "销售规格")) {
            table.append("| ").append(key).append(" | ").append(left.value(key))
                    .append(" | ").append(right.value(key)).append(" |\n");
        }
        var leftDiagonal = SCREEN_DIAGONAL.matcher(left.value("屏幕"));
        var rightDiagonal = SCREEN_DIAGONAL.matcher(right.value("屏幕"));
        if (leftDiagonal.find() && rightDiagonal.find()) {
            var inches = new BigDecimal(leftDiagonal.group(1)).subtract(new BigDecimal(rightDiagonal.group(1))).abs();
            var centimeters = inches.multiply(CENTIMETERS_PER_INCH);
            table.append("\n根据两款手机列出的屏幕尺寸计算，主屏对角线相差 ")
                    .append(inches.stripTrailingZeros().toPlainString()).append(" 英寸（")
                    .append(centimeters.stripTrailingZeros().toPlainString()).append(" 厘米）。\n");
        }
        return CatalogueAnswer.withEntries(table.toString(), left, right);
    }

    CatalogueAnswer compatibility(String phoneName, String accessoryName) {
        Entry phone = require("phone", phoneName);
        Entry accessory = require("accessory", accessoryName);
        return compatibility(phone, accessory);
    }

    CatalogueAnswer compatibilityForTurns(List<String> newestFirst) {
        List<Entry> phones = entries("phone");
        List<Entry> accessories = entries("accessory");
        Entry phone = StorePairMentions.resolve(newestFirst, phones, accessories);
        Entry accessory = StorePairMentions.resolve(newestFirst, accessories, phones);
        if (phone == null || accessory == null) {
            String missing = phone == null && accessory == null ? "手机和充电配件"
                    : phone == null ? "手机" : "充电配件";
            String clarification = "请确认本次要核对的" + missing + "具体型号。";
            if (phone == null) {
                clarification += "\n- 手机型号可在系统设置的设备信息中查看。";
            }
            if (accessory == null) {
                clarification += "\n- 充电配件型号可从机身铭牌、包装完整品名或具体官方商品页核对。"
                        + "标称功率、接口类型和套装简称只能缩小范围。";
            }
            clarification += "\n型号未核验前，实际协商功率待确认。";
            return new CatalogueAnswer(clarification, List.of(),
                    Map.of("level", "clarification", "display", clarification), true);
        }
        return compatibility(phone, accessory);
    }

    private CatalogueAnswer compatibility(Entry phone, Entry accessory) {
        List<String> exactEvidence = new ArrayList<>();
        boolean seriesEvidence = false;
        for (JsonNode item : accessory.details().path("compatibility")) {
            if (item.path("phoneId").asText().equals(phone.id())) {
                String statement = item.path("statement").asText();
                if (!statement.isBlank()) {
                    exactEvidence.add(statement);
                }
            } else if (item.path("phoneSeries").asText().equals(phone.series())) {
                seriesEvidence = true;
            }
        }
        String evidence = exactEvidence.isEmpty()
                ? (seriesEvidence ? "只有系列级公开资料。" : "缺少可核实的配对数据。") + "具体机型的实际协商功率未确认。"
                : "具体配对证据：" + String.join("；", exactEvidence);
        CatalogueAnswer answer = CatalogueAnswer.withEntries(phone.name() + " / " + accessory.name() + "\n" + evidence
                + "\n手机侧协议：" + phone.value("快充协议") + "。端口和配件标称："
                + accessory.value("输出") + "。", phone, accessory);
        String level = !exactEvidence.isEmpty() ? "exact_pair" : seriesEvidence ? "series_only" : "no_pair_data";
        return new CatalogueAnswer(answer.text(), answer.sources(), Map.of(
                "level", level, "phone", phone.id(), "accessory", accessory.id(),
                "phoneVersion", phone.evidenceVersion(), "accessoryVersion", accessory.evidenceVersion(),
                "rated_output", accessory.value("输出"), "pair_statements", List.copyOf(exactEvidence),
                "display", answer.text()), false);
    }

    private static JsonNode orderedJson(JsonNode node) {
        if (node.isObject()) {
            var ordered = JsonNodeFactory.instance.objectNode();
            var fields = new TreeMap<String, JsonNode>();
            node.fields().forEachRemaining(entry -> fields.put(entry.getKey(), entry.getValue()));
            fields.forEach((key, value) -> ordered.set(key, orderedJson(value)));
            return ordered;
        }
        if (node.isArray()) {
            var ordered = JsonNodeFactory.instance.arrayNode();
            node.forEach(value -> ordered.add(orderedJson(value)));
            return ordered;
        }
        return node;
    }

    CatalogueAnswer serviceCenters(String city) {
        List<Entry> found = entries("service_center").stream()
                .filter(entry -> normalize(entry.series()).replaceFirst("市$", "")
                        .equals(normalize(city).replaceFirst("市$", ""))).toList();
        Source official = new Source("小米授权服务网点", "https://www.mi.com/service/sitelist", null);
        if (found.isEmpty()) {
            return new CatalogueAnswer("当前目录没有该城市的已采集网点。可查：" + official.link(), List.of(official));
        }
        List<Entry> displayed = found.stream().limit(20).toList();
        String snapshot = String.join("\n\n", displayed.stream().map(Entry::describe).toList());
        List<Source> sources = new ArrayList<>(displayed.stream().map(Entry::source).toList());
        sources.add(official);
        return new CatalogueAnswer("公开目录快照（共 " + found.size() + " 条，最多展示 20 条）\n"
                + snapshot + "\n" + official.link(), sources);
    }

    static String normalize(String value) {
        return Normalizer.normalize(value, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT)
                .replaceAll("[\\s_-]+", "")
                .replaceAll("(?<=\\d)瓦", "w");
    }

    record Entry(String id, String kind, String name, String series, String sourceUrl, String checkedOn,
                 JsonNode details) {
        boolean matches(String key) {
            if (normalize(id).equals(key) || normalize(name).equals(key)) {
                return true;
            }
            for (JsonNode alias : details.path("aliases")) {
                if (normalize(alias.asText()).equals(key)) {
                    return true;
                }
            }
            return false;
        }

        boolean mentionedIn(String key) {
            return key.contains(normalize(name)) || details.path("aliases").valueStream()
                    .map(alias -> normalize(alias.asText()))
                    .anyMatch(alias -> alias.length() >= 2 && key.contains(alias));
        }

        String value(String key) {
            return details.path("fields").path(key).asText("资料未记录").replace("|", "｜")
                    .replaceAll("[\\r\\n]+", " ");
        }

        String evidenceVersion() {
            return DigestUtil.sha256Hex(String.join("\n", id, kind, name, series, sourceUrl, checkedOn,
                    orderedJson(details).toString()));
        }

        Source source() {
            return new Source(name, sourceUrl, checkedOn);
        }

        String describe() {
            var result = new StringBuilder(name).append("（标识 ").append(id).append("）\n");
            details.path("fields").fields().forEachRemaining(field ->
                    result.append("- ").append(field.getKey()).append("：").append(field.getValue().asText())
                            .append('\n'));
            return result.append(source().link()).toString();
        }

        CatalogueAnswer answer() {
            return new CatalogueAnswer(describe(), List.of(source()));
        }

        CatalogueAnswer policyAnswer() {
            if (!"quick-repair".equals(id) || !"https://www.mi.com/service/quick-repair".equals(sourceUrl)) {
                return answer();
            }
            JsonNode fields = details.path("fields");
            String audience = fields.path("服务对象").asText("").strip();
            String conditions = fields.path("快修范围").asText("").strip();
            String booking = fields.path("官方预约").asText("").strip();
            String legacyDemo = "；本项目写入的是演示号源";
            if (booking.endsWith(legacyDemo)) {
                booking = booking.substring(0, booking.length() - legacyDemo.length()).strip();
            }
            if (audience.isEmpty() || conditions.isEmpty() || booking.isEmpty()) {
                return new CatalogueAnswer("本次快修资料字段不完整。请通过" + source().link() + "核对。",
                        List.of(source()), Map.of(), true);
            }
            String display = """
                    **服务对象**：%s。

                    **适用条件**：%s。具体机型、门店、故障项目和费用需向官方核验。

                    **官方预约**：%s。具体可约时间和实时号源以官方入口显示为准。

                    %s
                    """.formatted(audience, conditions, booking, source().link()).strip();
            return new CatalogueAnswer(display, List.of(source()), Map.of(), false, true);
        }
    }

    record Source(String title, String url, String checkedOn) {
        String link() {
            return "[" + title + "](" + url + ")" + (checkedOn == null ? "" : "（核对日期 " + checkedOn + "）");
        }
    }

    record CatalogueAnswer(String text, List<Source> sources, Map<String, Object> chargingEvidence, boolean clarification,
                           boolean verifiedQuickRepair) {
        CatalogueAnswer(String text, List<Source> sources, Map<String, Object> chargingEvidence, boolean clarification) {
            this(text, sources, chargingEvidence, clarification, false);
        }

        CatalogueAnswer(String text, List<Source> sources) {
            this(text, sources, Map.of(), false);
        }

        static CatalogueAnswer withEntries(String text, Entry... entries) {
            List<Source> sources = Arrays.stream(entries).map(Entry::source).toList();
            return new CatalogueAnswer(text + "\n" + String.join("\n", sources.stream().map(Source::link).toList()),
                    sources);
        }
    }
}
