// Logs each test file as it starts and finishes, with a timestamp, so a run that stops making
// progress shows which files are still in flight. Jest's default reporter prints a file only when
// it finishes. A heartbeat every 60 s lists the files that have been running longest.
const path = require('path');

class ProgressReporter {
  constructor() {
    this.running = new Map();
    this.timer = null;
  }

  onRunStart() {
    this.timer = setInterval(() => {
      const now = Date.now();
      const longest = [...this.running.entries()]
        .map(([file, start]) => [file, Math.round((now - start) / 1000)])
        .sort((a, b) => b[1] - a[1])
        .slice(0, 12)
        .map(([file, secs]) => `${file} ${secs}s`);
      process.stderr.write(`[progress] ${new Date().toISOString()} in flight (${this.running.size}): ${longest.join(', ')}\n`);
    }, 60_000);
    this.timer.unref();
  }

  onTestFileStart(test) {
    const file = path.relative(process.cwd(), test.path);
    this.running.set(file, Date.now());
    process.stderr.write(`[progress] start ${file}\n`);
  }

  onTestFileResult(test) {
    const file = path.relative(process.cwd(), test.path);
    const start = this.running.get(file);
    this.running.delete(file);
    process.stderr.write(`[progress] done ${file} ${start ? Math.round((Date.now() - start) / 1000) : '?'}s\n`);
  }

  onRunComplete() {
    if (this.timer) clearInterval(this.timer);
  }
}

module.exports = ProgressReporter;
