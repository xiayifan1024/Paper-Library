'use strict';

// Run with node tests/status_editor.cjs <built library with at least 3 papers>.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright');

/** Replace the interactive picker, limiting the test to two disposable files. */
async function installPicker(page, folder) {
  const files = new Map(['index.html', 'library.json'].map(
      name => [name, path.join(folder, name)]));
  await page.exposeFunction('readCopy', name => fs.readFileSync(files.get(name), 'utf8'));
  await page.exposeFunction('writeCopy', (name, text) => {
    fs.writeFileSync(files.get(name), text);
  });
  await page.addInitScript(name => {
    window.showDirectoryPicker = async () => {
      if (window.cancelPicker) throw new DOMException('Cancelled', 'AbortError');
      return {
        name: window.wrongFolder ? 'other' : name,
        keys: () => ['index.html', 'library.json'],
        getFileHandle: async file => ({
          getFile: async () => new Blob([await window.readCopy(file)]),
          createWritable: async () => {
            if (window.failPage && file === 'index.html') {
              throw new DOMException('Read only', 'NotAllowedError');
            }
            let data;
            return {
              write: async text => { data = text; },
              close: () => window.writeCopy(file, data),
              abort: async () => {},
            };
          },
        }),
      };
    };
  }, path.basename(folder));
}

async function verify(page, folder) {
  const catalog = path.join(folder, 'library.json');
  const read = () => JSON.parse(fs.readFileSync(catalog, 'utf8'));
  const original = read();
  const expected = structuredClone(original);
  const errors = [];
  page.on('pageerror', error => errors.push(error));
  await installPicker(page, folder);
  await page.goto(pathToFileURL(path.join(folder, 'index.html')).href);
  await page.waitForSelector('#welcome[open]');
  await page.evaluate(() => { window.cancelPicker = true; });
  await page.click('#startEditing');
  await page.waitForSelector('#welcomeError:has-text("取消")');
  await page.click('#browseOnly');
  await page.reload();
  assert.equal(await page.isVisible('#welcome'), false);
  assert.equal(await page.locator('.pick').count(), 0);
  await page.click('#connect');
  await page.evaluate(() => { window.cancelPicker = true; });
  await page.click('#choose');
  await page.waitForSelector('#feedback:has-text("取消")');
  await page.evaluate(() => {
    window.cancelPicker = false;
    window.wrongFolder = true;
  });
  await page.click('#choose');
  await page.waitForSelector('#feedback:has-text("不匹配")');
  assert.deepEqual(read(), original);
  await page.evaluate(() => { window.wrongFolder = false; });
  await page.locator('article h2 a').first().click();
  await page.click('#detailChoose');
  await page.waitForSelector('#detail .linkEditor input[name="paper"]:visible');
  await page.waitForSelector('#detail .status select:visible');
  await page.click('#close');
  await page.waitForSelector('#batch');
  const first = page.locator('article').first();
  const value = original.papers[0].reading_status === 'read' ? 'unread' : 'read';
  await first.locator('.status select').selectOption(value);
  await page.waitForSelector('#feedback:has-text("已保存")');
  expected.revision++;
  expected.papers[0].reading_status = value;
  assert.deepEqual(read(), expected);
  await first.locator('h2 a').click();
  await page.waitForSelector('.linkEditor input[name="paper"]:visible');
  assert.equal(await page.isVisible('.linkEditor input[name="project"]'), true);
  await page.fill('.linkEditor input[name="project"]', 'javascript:alert(1)');
  await page.click('.linkEditor button');
  await page.waitForSelector('.linkEditor span:has-text("HTTPS")');
  assert.deepEqual(read(), expected);
  const urls = {paper: 'https://example.org/paper', project: 'https://example.org/code'};
  for (const [key, url] of Object.entries(urls)) {
    await page.fill('.linkEditor input[name="' + key + '"]', url);
  }
  await page.click('.linkEditor button');
  await page.waitForSelector('#detailFeedback:has-text("网址已保存")');
  expected.revision++;
  expected.papers[0].links = {...expected.papers[0].links, ...urls};
  assert.deepEqual(read(), expected);
  assert.equal(await page.locator('.sourceLine a').count(), 2);
  await page.selectOption('#detail .status select', 'reading');
  await page.waitForSelector('#detailFeedback:has-text("已保存")');
  expected.revision++;
  expected.papers[0].reading_status = 'reading';
  assert.deepEqual(read(), expected);
  await page.click('#close');
  await page.check('#all');
  await page.fill('#q', original.papers[0].id);
  assert.equal(await page.locator('.pick:checked').count(), 1);
  await page.fill('#q', '');
  assert.equal(await page.locator('.pick:checked').count(), 1);
  await page.locator('.pick').nth(1).check();
  await page.selectOption('#bulkStatus', 'skimmed');
  page.once('dialog', dialog => dialog.accept());
  await page.click('#applyStatus');
  await page.waitForSelector('#feedback:has-text("已保存")');
  expected.revision++;
  expected.papers[0].reading_status = 'skimmed';
  expected.papers[1].reading_status = 'skimmed';
  assert.deepEqual(read(), expected);
  await page.reload();
  assert.equal(await first.locator('.status').textContent(), '略读');
  await first.locator('h2 a').click();
  await page.waitForSelector('.sourceLine a[href="https://example.org/code"]');
  await page.click('#close');
  await page.check('input[value="略读"]');
  assert.equal(await page.locator('article').count(),
      expected.papers.filter(p => p.reading_status === 'skimmed').length);
  await page.click('#reset');
  await page.click('#connect');
  await page.click('#choose');
  await page.waitForSelector('#batch');
  const changed = JSON.stringify(expected) + '\n';
  fs.writeFileSync(catalog, changed);
  await first.locator('select').selectOption('read');
  await page.waitForSelector('#feedback:has-text("停止写入")');
  assert.equal(fs.readFileSync(catalog, 'utf8'), changed);
  await page.click('#connect');
  await page.click('#choose');
  await page.waitForSelector('#batch');
  await page.evaluate(() => { window.failPage = true; });
  await first.locator('select').selectOption('read');
  await page.waitForSelector('#feedback:has-text("papers build")');
  expected.papers[0].reading_status = 'read';
  expected.revision++;
  assert.deepEqual(read(), expected);
  assert.deepEqual(errors, []);
}

async function main() {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'paper-status-'));
  let browser;
  try {
    for (const name of ['library.json', 'index.html']) {
      fs.copyFileSync(path.join(process.argv[2], name), path.join(folder, name));
    }
    browser = await chromium.launch({channel: 'chrome', headless: true});
    const page = await browser.newPage({offline: true});
    page.setDefaultTimeout(4000);
    await verify(page, folder);
    console.log('Status editor tests passed on disposable copies.');
  } finally {
    await browser?.close();
    for (const name of ['library.json', 'index.html']) {
      fs.rmSync(path.join(folder, name), {force: true});
    }
    fs.rmdirSync(folder);
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
