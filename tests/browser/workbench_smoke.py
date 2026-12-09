"""Exercise a running workbench and its API with two local mock-model runs."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import fitz
from playwright.sync_api import expect, sync_playwright


def check_workbench(url: str) -> None:
    with TemporaryDirectory() as temporary, sync_playwright() as playwright:
        pdf = Path(temporary) / "review-paper.pdf"
        with fitz.open() as document:
            page = document.new_page()
            page.insert_textbox(
                fitz.Rect(60, 60, 520, 730),
                "A local evaluation of document search\n"
                "Abstract\nWe evaluate retrieval using a small collection of research documents. "
                "Our baseline compares token overlap. We report precision on held-out queries. "
                * 4,
            )
            document.save(pdf)
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(30_000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        page.get_by_role("button", name="New Run", exact=True).click()
        expect(page.get_by_role("dialog")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_have_count(0)
        run_ids = []
        for mode in ("reproduce", "productize"):
            page.get_by_role("button", name="New Run", exact=True).click()
            dialog = page.get_by_role("dialog")
            dialog.get_by_label("Mode", exact=True).select_option(mode)
            dialog.locator('input[type="file"]').set_input_files(str(pdf))
            expect(dialog.get_by_role("button", name=pdf.name)).to_be_visible()
            dialog.get_by_role("checkbox").check()
            if mode == "reproduce":
                dialog.get_by_label("Goal", exact=True).select_option(
                    "understand paper"
                )
            with page.expect_response(
                lambda response: response.url.endswith("/api/runs")
                and response.request.method == "POST"
            ) as submission:
                dialog.get_by_role("button", name="Run Agents").click()
            response = submission.value
            assert response.ok, response.status
            run_id = response.json()["run_id"]
            run_ids.append(run_id)
            expect(dialog).to_have_count(0)
            if mode == "reproduce":
                page.get_by_role("tab", name="Artifacts").click()
                page.get_by_role("button", name="report.md", exact=True).first.click(
                    timeout=90_000
                )
                download = page.get_by_role("link", name="Download file")
                with page.expect_download() as saved:
                    download.click()
                assert saved.value.suggested_filename == "report.md"
                assert saved.value.path().stat().st_size > 0
            else:
                page.get_by_role("tab", name="Product Design").click()
                button = page.get_by_role(
                    "button", name="Select & Scaffold Proposal"
                ).first
                button.click(timeout=90_000)
                expect(page.get_by_text("Selected proposal", exact=True)).to_be_visible(
                    timeout=90_000
                )
            page.reload()
            expect(page.get_by_text(run_id, exact=True).first).to_be_visible()
            print(f"{mode} upload, run, outputs and tab restore passed")
        page.get_by_label("Run history").click()
        expect(page.locator(".history-list button").nth(1)).to_be_visible()
        page.locator(".history-list button").nth(1).click()
        expect(page.get_by_text(run_ids[0], exact=True).first).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            "Mobile layout overflows"
        )
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:3000")
    check_workbench(parser.parse_args().url)
