// Added alongside the project's existing reporters only during observation.
// It must never change the run: every method catches its own errors, it prints
// nothing on success, and it does not count as a reporter that prints to stdio, so
// Playwright's choice of default terminal output is the same with or without it.
const fs = require('node:fs');
const path = require('node:path');

function warn(error) {
  try {
    process.stderr.write(`DiffProwl reporter disabled (${error && error.code || 'error'})\n`);
  } catch {
    // Nothing else is safe to do.
  }
}

function relative(file) {
  return file ? path.relative(process.cwd(), file).split(path.sep).join('/') : null;
}

module.exports = class DiffProwlReporter {
  printsToStdio() {
    return false;
  }

  onBegin(config, suite) {
    try {
      this.tests = suite.allTests();
      this.version = config.version;
      this.maxFailures = config.maxFailures;
      this.globalError = false;
      // Setup code shared by every test: the observer checks that its own static
      // analysis of the configuration found the same files.
      this.configFile = relative(config.configFile);
      this.globalSetup = [config.globalSetup, config.globalTeardown].flat().filter(Boolean).map(relative);
      this.setupProjects = [...new Set(config.projects.flatMap(project =>
        [...(project.dependencies || []), ...(project.teardown ? [project.teardown] : [])]))];
    } catch (error) {
      this.tests = undefined;
      warn(error);
    }
  }

  onError() {
    this.globalError = true;
  }

  onEnd(result) {
    try {
      const directory = process.env.DIFFPROWL_RESULTS_DIR;
      if (!this.tests || !directory) return;
      const cases = this.tests.map(test => ({
        id: test.id, // Includes project, title path and repeat index.
        project: test.parent.project()?.name ?? null,
        group: relative(test.location.file),
        titlePath: test.titlePath().slice(3), // Drops the root, project and file suites.
        line: test.location.line,
        tags: test.tags || [],
        outcome: test.outcome(),
        expected: test.expectedStatus,
        // workerIndex -1: Playwright skipped the attempt without starting it.
        attempts: test.results.map(attempt => attempt.workerIndex === -1 ? 'notRun' : attempt.status),
      }));
      fs.writeFileSync(path.join(directory, 'playwright.json'), JSON.stringify({
        version: this.version,
        status: result.status,
        globalError: this.globalError,
        maxFailures: this.maxFailures,
        configFile: this.configFile,
        globalSetup: this.globalSetup,
        setupProjects: this.setupProjects,
        cases,
      }), {flag: 'wx', mode: 0o600});
    } catch (error) {
      warn(error);
    }
  }
};
