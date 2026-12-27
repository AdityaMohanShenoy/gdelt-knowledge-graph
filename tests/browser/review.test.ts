import { expect, test } from "vitest";
import { spanFromUtf16, entityLabels } from "../../frontend/review.js";

test("entity selections retain code point offsets after emoji and whitespace", () => {
	const text = "🪧 Delhi ";
	expect(spanFromUtf16(text, text.length, 2)).toEqual({
		text: "Delhi",
		start_char: 2,
		end_char: 7,
	});
	expect(() => spanFromUtf16(text, 1, 3)).toThrow("Unicode");
	expect(() => spanFromUtf16(text, 2, 3)).toThrow("nonempty");
});

test("custom entity schemas require nonempty labels and descriptions", () => {
	expect(entityLabels({ entity_schema: { UNION: "Labour union" } })).toEqual([
		"UNION",
	]);
	expect(() => entityLabels({ entity_schema: { UNION: "" } })).toThrow(
		"invalid",
	);
});
