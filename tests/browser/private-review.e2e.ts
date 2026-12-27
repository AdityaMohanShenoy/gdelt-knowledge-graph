import { readFile, writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
import { expect, test } from "@playwright/test";

test("a reviewer can recover a draft and sign only entered decisions", async ({
	page,
}, info) => {
	const template = await readFile("paper/review.html", "utf8");
	const endpoint = {
		date: "2024-02-10",
		places: [],
		evidence: [["article", "The union marched over wages."]],
	};
	const data = {
		version: "test-dataset",
		links: [
			{
				id: "link-a",
				cause: { ...endpoint, label: "Wages" },
				effect: { ...endpoint, label: "March" },
			},
		],
		sources: { article: ["Union march", "The union marched over wages."] },
		qa: [
			{
				id: "q-1",
				kind: "direct",
				question: "Why march?",
				targets: ["Wages"],
				rule: "Identify the cause.",
				evidence: [],
				slots: { A: "Wages", B: "Weather" },
			},
		],
	};
	const path = info.outputPath("review.html");
	await writeFile(
		path,
		template.replace("REVIEW_DATA_HERE", JSON.stringify(data)),
	);
	await page.goto(pathToFileURL(path).href);
	await expect(page.locator("#finish")).toBeDisabled();
	await page.getByRole("button", { name: "Supported", exact: true }).click();
	await page.reload();
	await expect(page.locator('[data-v="accept"]')).toHaveAttribute(
		"aria-pressed",
		"true",
	);
	await page.locator("#qa").click();
	await page
		.getByRole("button", { name: "Meets criterion", exact: true })
		.first()
		.click();
	await page.locator("#finish").click();
	await page.locator("#initials").fill("TEST");
	await expect(page.locator("#export")).toBeDisabled();
	await page.locator("#attest").check();
	const download = page.waitForEvent("download");
	await page.locator("#export").click();
	const result = JSON.parse(
		await readFile(await (await download).path(), "utf8"),
	);
	expect(result).toMatchObject({
		version: data.version,
		reviewer: "TEST",
		signed: true,
		attested: true,
	});
	expect(result.ratings).toEqual({ "link-a": "accept", "q-1-A": "accept" });
});
