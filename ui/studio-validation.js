(function (root) {
  "use strict";

  function isHtmlDocument(value) {
    const markup = String(value ?? "").trimStart();
    return /^(?:<!doctype\\s+html\\b|<html(?:\\s|>))/i.test(markup);
  }

  const validation = Object.freeze({ isHtmlDocument });
  if (root) root.Layer17StudioValidation = validation;
  if (typeof module !== "undefined" && module.exports) module.exports = validation;
})(typeof globalThis !== "undefined" ? globalThis : this);
