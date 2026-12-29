'use strict';

function formatProcessExit(code, signal, stderr) {
  const errText = String(stderr || '').trim();
  const tail = errText ? errText.slice(-400) : '';
  if (signal) {
    const signalPart = `exited ${code} (signal ${signal})`;
    return tail ? `${signalPart}: ${tail}` : signalPart;
  }
  if (tail) return tail;
  return `exited ${code}`;
}

function isRetryableProcessFailure(code, signal, message) {
  if (signal) return true;
  if (code === null || code === undefined) return true;
  const text = String(message || '');
  return /signal SIG(?:KILL|TERM|ABRT|SEGV)/i.test(text) || /exited null\b/i.test(text);
}

module.exports = { formatProcessExit, isRetryableProcessFailure };
