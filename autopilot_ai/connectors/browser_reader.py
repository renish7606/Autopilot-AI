"""Fresh script-free browser contexts. No sessions, downloads, uploads or submissions."""

from urllib.parse import urlsplit

from ..browser import _validate_public_url


async def inspect_page(browser, name: str, url: str, label: str = "", value: str = "") -> dict:
    cache = {}
    _validate_public_url(url, cache)
    context = await browser.new_context(java_script_enabled=False, accept_downloads=False, service_workers="block")
    try:
        page = await context.new_page()
        page.set_default_timeout(6000)
        session = await context.new_cdp_session(page)
        click_host = None

        async def guard(event):
            request = event["request"]
            args = {"requestId": event["requestId"]}
            try:
                if request["method"] != "GET" or event["resourceType"] != "Document":
                    raise ValueError()
                if click_host and urlsplit(request["url"]).netloc != click_host:
                    raise ValueError()
                _validate_public_url(request["url"], cache)
            except ValueError:
                await session.send("Fetch.failRequest", {**args, "errorReason": "BlockedByClient"})
            else:
                await session.send("Fetch.continueRequest", args)

        session.on("Fetch.requestPaused", guard)
        await session.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
        response = await page.goto(url, wait_until="domcontentloaded", timeout=15000)
        if not response or not response.ok:
            raise ValueError("Page did not return a successful response.")
        _validate_public_url(page.url, cache)
        extra = {}
        if name == "mcp_browser_click":
            link = page.get_by_role("link", name=label, exact=True)
            if await link.count() != 1 or await link.get_attribute("target") not in (None, "", "_self"):
                raise ValueError("Choose one unique link that opens in the current tab.")
            target = await link.evaluate("a => a.href")
            _validate_public_url(target, cache)
            if urlsplit(target).netloc != urlsplit(page.url).netloc:
                raise ValueError("Only links on the current host can be clicked.")
            click_host = urlsplit(target).netloc
            async with page.expect_navigation(wait_until="domcontentloaded", timeout=12000) as navigation:
                await link.click()
            response = await navigation.value
            if not response or not response.ok:
                raise ValueError("The link did not open a new document.")
            extra.update(label=label, target=target)
        elif name == "mcp_browser_fill":
            field = page.get_by_role("textbox", name=label, exact=True)
            if await field.count() != 1:
                field = page.get_by_role("searchbox", name=label, exact=True)
            if await field.count() != 1 or not await field.evaluate(
                "e => ['text','search','textarea'].includes(e.type) && !e.matches('[readonly],[disabled]')"
            ):
                raise ValueError("Choose one editable, non-password text field.")
            await field.fill(value)
            extra.update(label=label, matched=await field.input_value() == value, submitted=False)
        elif name == "mcp_browser_links":
            links = await page.locator("a[href]").evaluate_all(
                "els => els.slice(0,100).map(a => [a.innerText.slice(0,120), a.href.slice(0,2048)])")
            extra["links"] = []
            for title, href in links:
                if not href.startswith(("https://", "http://")) or "@" in href:
                    continue
                if not urlsplit(href).hostname:
                    continue
                extra["links"].append({"title": title, "url": href})
                if len(extra["links"]) >= 25:
                    break
        elif name == "mcp_browser_snapshot":
            extra["headings"] = await page.locator("h1,h2,h3").evaluate_all(
                "els => els.slice(0,20).map(e => e.innerText.slice(0,160))")
        else:
            raise ValueError("Unknown browser operation.")
        text = await page.locator("body").inner_text()
        return {"requested_url": url, "url": _validate_public_url(page.url, cache),
                "http_status": response.status, "title": (await page.title())[:300],
                "text": text[:4000], "truncated": len(text) > 4000, **extra}
    finally:
        await context.close()
