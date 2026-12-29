const test = require("node:test");
const assert = require("node:assert/strict");
const { isHtmlDocument } = require("../ui/studio-validation.js");

test("accepts standard HTML5 documents", () => {
  assert.equal(isHtmlDocument("<!doctype html><html><head></head><body></body></html>"), true);
  assert.equal(isHtmlDocument("<!DOCTYPE HTML><html><body>ok</body></html>"), true);
  assert.equal(isHtmlDocument("  \n<html lang=\"en\"><body>ok</body></html>"), true);
  assert.equal(isHtmlDocument("<html><body>ok</body></html>"), true);
});

test("rejects fragments and non-HTML input", () => {
  assert.equal(isHtmlDocument("<div>fragment</div>"), false);
  assert.equal(isHtmlDocument("<htmlx>not a root html tag</htmlx>"), false);
  assert.equal(isHtmlDocument(""), false);
  assert.equal(isHtmlDocument("not html"), false);
});
