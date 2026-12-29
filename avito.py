import argparse
import json
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit, parse_qsl

from playwright.sync_api import sync_playwright, Error, TimeoutError as BrowserTimeout


def valid(url):
    u = urlsplit(url)
    return u.scheme == 'https' and u.netloc in ('avito.ru', 'www.avito.ru') and '\\' not in url


CARDS = '''nodes => nodes.map(n => {
    const link = n.querySelector('a[data-marker="item-title"],h3 a,a[itemprop="url"]');
    const text = s => n.querySelector(s)?.innerText?.trim() || null;
    return {id:n.dataset.itemId, title:link?.innerText?.trim() || link?.title,
        url:link?.href?.split('?')[0], price:text('[data-marker="item-price"]'),
        location:text('[data-marker="item-address"], [data-marker="item-location"]'),
        date:text('[data-marker="item-date"]')};
})'''


def collect(page, url):
    result = dict(source=url, network=[], items=[], status='unknown')

    def observe(response):
        req = response.request
        u = urlsplit(response.url)
        if req.resource_type == 'document' and response.frame == page.main_frame:
            result['http'] = response.status
        if req.resource_type in ('document', 'xhr', 'fetch') and (u.hostname or '').endswith('.avito.ru'):
            result['network'].append([req.method, u.path, response.status, req.resource_type])

    page.on('response', observe)
    try:
        response = page.goto(url, wait_until='domcontentloaded', timeout=45000)
        result['http'] = response.status if response else None
        result['title'] = page.title()
        if response and response.status == 439:
            try:
                page.wait_for_function('''() => document.body && document.title && !document.title.includes('проверка безопасности')''', timeout=30000)
                result.update(title=page.title())
            except BrowserTimeout:
                result['status'] = 'blocked'
                return result
        if not valid(page.url):
            result['status'] = 'redirect'
            return result
        if 'доступ ограничен' in result['title'].lower() or result['http'] in (403, 429, 439):
            result['status'] = 'blocked'
            return result
        if (result['http'] or 0) >= 400:
            result['status'] = 'http_error'
            return result
        page.wait_for_function('''() => document.querySelector('[data-marker="item"][data-item-id]') ||
            /доступ ограничен|подтвердите, что вы не робот|ничего не найдено|ничего не нашли/i.test(document.body.innerText.slice(0,2000))''', timeout=20000)
        body = page.locator('body').inner_text()[:2000].lower()
        if 'доступ ограничен' in body or 'вы не робот' in body:
            result['status'] = 'blocked'
            return result
        a, b = map(urlsplit, (url, page.url))
        if not valid(page.url) or a.path.rstrip('/') != b.path.rstrip('/') or not set(parse_qsl(a.query, True)) <= set(parse_qsl(b.query, True)):
            result['status'] = 'filters_changed'
            return result
        if 'ничего не найдено' in body or 'ничего не нашли' in body:
            result['status'] = 'empty'
            return result
        cards = page.locator('[data-marker="item"][data-item-id]').evaluate_all(CARDS)
        items = {x['id']: x for x in cards if x.get('title') and valid(x.get('url') or '')}
        result.update(items=list(items.values()), status='ok' if items and len(items)==len(cards) else 'partial')
    except Error as exc:
        result.update(status='browser_error', error=str(exc).splitlines()[0])
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('urls', nargs='+')
    args = parser.parse_args()
    if not all(map(valid, args.urls)):
        parser.error('Нужны HTTPS-ссылки на Avito')
    sys.stdout.reconfigure(encoding='utf-8')
    failed = False
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=False)
        try:
            for url in args.urls:
                page = browser.new_page(locale='ru-RU')
                result = collect(page, url)
                result['checked_at'] = datetime.now(timezone.utc).isoformat()
                print(json.dumps(result, ensure_ascii=False), flush=True)
                page.close()
                failed |= result['status'] not in ('ok', 'empty')
                if result['status'] == 'blocked':
                    break
        finally:
            browser.close()
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
