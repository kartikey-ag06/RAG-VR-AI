"""Local browser regression for Admin product toggles, Upload and missing Expert rooms.

Run against a disposable local server with RAGVR_QA_ADMIN set to its synthetic
platform token. The Admin check creates one temporary organisation.
"""
import argparse
import os
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def check_admin(page, base, token):
    page.goto(base + "/admin")
    page.locator("#tok").fill(token)
    page.locator("#save").click()
    tenant = page.locator("#tenant")
    expect(tenant).to_be_enabled(timeout=15000)
    identifier = "ui-qa-" + uuid4().hex[:10]
    page.locator("#tenant-create-id").fill(identifier)
    page.locator("#tenant-create-name").fill("Synthetic UI regression")
    page.locator("#tenant-create-form button").click()
    expect(tenant).to_have_value(identifier, timeout=15000)

    card = page.locator('[data-pack-card="cold_chain"]')
    toggle = card.locator('[data-pack="cold_chain"]')
    expect(toggle).to_be_visible(timeout=15000)
    if toggle.is_checked():
        toggle.uncheck()
    else:
        toggle.check()
    card.locator("[data-edit-pack]").click()
    drawer = card.locator("dialog")
    expect(drawer).to_be_visible()
    initial = drawer.locator('[data-ai-model="ai.provider"]').input_value()
    drawer.locator('[data-ai-model="ai.provider"]').select_option("groq" if initial != "groq" else "bedrock")
    page.keyboard.press("Escape")
    expect(drawer).to_be_hidden()
    card.locator("[data-edit-pack]").click()
    expect(drawer.locator('[data-ai-model="ai.provider"]')).to_have_value(initial)
    print("Admin product toggle, settings drawer and discard passed.")


def check_upload(page, base, token):
    page.goto(base + "/upload")
    upload = page.get_by_role("button", name="choose files")
    with page.expect_file_chooser() as chooser:
        upload.press("Space")
    assert chooser.value.is_multiple()
    # An intercepted error response exercises the real page's error handling.
    page.route("**/api/files", lambda route: route.fulfill(status=503, json={"error": "unavailable"}))
    try:
        page.reload()
        expect(page.locator("#summary")).to_contain_text("Could not load documents (HTTP 503).")
    finally:
        page.unroute("**/api/files")
    response = page.request.post(base + "/api/admin/users",
                                 headers={"X-VR-Token": token},
                                 data={"name": "Synthetic upload admin", "role": "admin"})
    assert response.ok, response.status
    member = response.json()
    name = "upload-qa-" + uuid4().hex[:8] + ".txt"
    row = page.locator("#rows tr").filter(has_text=name)

    def use_credential(value):
        page.locator("#token").fill(value)
        page.locator("#token").dispatch_event("change")

    page.evaluate("""() => {
        window.prompt = (message) => message.startsWith('Machine') ? 'QA-TAG' : 'qa-restricted';
        window.confirm = () => true;
    }""")
    try:
        use_credential(member["token"])
        page.locator("#picker").set_input_files(
            {"name": name, "mimeType": "text/plain", "buffer": (name + " contains disposable QA text.").encode()}
        )
        expect(row.locator(".badge.ready")).to_be_visible(timeout=30000)
        with page.expect_response(lambda r: r.request.method == "PATCH" and "/api/files/" in r.url) as saved:
            row.get_by_role("button", name="Tags").click()
        assert saved.value.ok, (saved.value.status, saved.value.text())
        expect(row).to_contain_text("QA-TAG", timeout=15000)
        expect(row).to_contain_text("qa-restricted")
        with page.expect_response(lambda r: r.url.endswith("/api/files")):
            use_credential("")
        expect(row).to_have_count(0)
        use_credential(member["token"])
        expect(row).to_be_visible(timeout=15000)
        row.get_by_role("button", name="Delete").click()
        expect(row).to_have_count(0)
    finally:
        use_credential(token)
        page.request.delete(base + "/api/admin/users/" + member["user"]["id"],
                            headers={"X-VR-Token": token})
    print("Upload keyboard chooser, list errors, metadata edit and group visibility passed.")


def check_expert(page, base):
    page.goto(base + "/expert?room=qa-missing-" + uuid4().hex)
    expect(page.locator("#state")).to_contain_text("This call is no longer available.")
    expect(page.get_by_role("button", name="End call")).to_be_disabled()
    print("Expert unavailable-call feedback passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8767")
    parser.add_argument("--chrome", help="Optional local Chromium or Edge executable")
    args = parser.parse_args()
    if urlsplit(args.base).hostname not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("Use a disposable local server.")
    token = os.environ.get("RAGVR_QA_ADMIN")
    if not token:
        parser.error("Set RAGVR_QA_ADMIN to the local server's synthetic admin token.")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chrome)
        context = browser.new_context(viewport={"width": 375, "height": 812})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        check_admin(page, args.base, token)
        check_upload(page, args.base, token)
        check_expert(page, args.base)
        assert not errors, errors


if __name__ == "__main__":
    main()
