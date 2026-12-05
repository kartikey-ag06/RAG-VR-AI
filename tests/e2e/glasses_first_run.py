"""Check the built WebXR onboarding and browser speech fallback."""
import argparse
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8765")
    parser.add_argument("--chrome")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with sync_playwright() as playback:
        browser = playback.chromium.launch(executable_path=args.chrome)
        page = browser.new_page(viewport={"width": 1024, "height": 800})
        page.add_init_script("""(() => {
          class Recognition {
            start() { window.qaRecognition = this; }
            stop() { this.onend?.(); }
            abort() { this.onend?.(); }
          }
          Object.defineProperty(window, "SpeechRecognition", {value: Recognition, configurable: true});
          window.qaSpoken = [];
          window.speechSynthesis.speak = (utterance) => window.qaSpoken.push(utterance.text);
        })()""")
        page.on("pageerror", lambda err: print("Browser error:", err))
        page.goto(args.base)
        tutorial = page.get_by_role("dialog", name="Ask with your glasses")
        expect(tutorial).to_be_visible(timeout=45_000)
        if args.screenshots:
            args.screenshots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=args.screenshots / "glasses-tutorial.png")
        tutorial.get_by_role("button", name="Skip").click()
        expect(tutorial).to_be_hidden()
        page.reload()
        expect(tutorial).to_be_visible(timeout=45_000)
        tutorial.get_by_role("button", name="Got it").click()
        page.reload()
        expect(page.locator("#rag-ui")).to_be_visible(timeout=45_000)
        expect(tutorial).to_be_hidden()
        page.get_by_role("button", name="Tools").click()
        expect(page.get_by_role("button", name="Call remote expert")).to_be_visible()
        expect(page.locator("#t-pin")).to_be_visible()
        expect(page.get_by_role("button", name="Report")).to_be_visible()
        expect(page.get_by_role("button", name="Captions")).to_be_hidden()
        if args.screenshots:
            page.screenshot(path=args.screenshots / "glasses-tools.png")
        page.get_by_text("More tools", exact=True).click()
        expect(page.get_by_role("button", name="Captions")).to_be_visible()
        page.get_by_role("button", name="Settings").click()
        page.get_by_role("button", name="Show tutorial again").click()
        expect(tutorial).to_be_visible()
        page.evaluate("localStorage.removeItem('vr-rag-tutorial-seen')")
        tutorial.get_by_role("button", name="Don't show again").click()
        assert page.evaluate("localStorage.getItem('vr-rag-tutorial-seen')") == "1"
        page.locator("#s-wk").check()
        page.wait_for_function("() => !!window.qaRecognition", timeout=5000)
        page.evaluate("""() => window.qaRecognition.onresult({
          resultIndex: 0,
          results: [{0: {transcript: 'Hey Glasses, a'}, isFinal: true}]
        })""")
        retry = "Sorry, I didn't catch that - please try again"
        expect(page.locator("#rag-voice")).to_have_text(retry)
        assert page.evaluate("window.qaSpoken")[-1] == retry
        page.locator("#s-wk").uncheck()
        page.locator("[data-tab=ask]").click()
        page.locator("#rag-mic").click()
        page.evaluate("window.qaRecognition.stop()")
        expect(page.locator("#rag-voice")).to_have_text(retry)
        assert page.evaluate("window.qaSpoken")[-1] == retry
        page.context.set_offline(True)
        expect(page.locator("#rag-offline")).to_contain_text("documents already loaded")
        print("Glasses tutorial, tools, push-to-talk and wake-word feedback passed.")


if __name__ == "__main__":
    main()
