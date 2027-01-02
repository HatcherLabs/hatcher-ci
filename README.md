# Hatcher CI

Run offline tests for public GitHub repositories on your own Linux machine. A systemd timer checks branch heads every five minutes. Each changed revision gets a fresh Docker container. Optionally publish **Hatcher CI / Linux** on the exact GitHub commit.

```text
GitHub branch  →  poll and fetch  →  offline test container  →  local result
                                                              ↓ optional
                                                       GitHub commit status
```

No GitHub Actions runner, inbound webhook, database or GitHub credential is needed for local results. Branch testing is the default. PR polling is opt-in. The worker never deploys software.

[![Hatcher CI Linux status](https://hatcher.host/opensource/ci/hatcher-ci.svg)](https://hatcher.host/opensource/ci/)

## Why did the same commit fail twice and then pass?

[Open the interactive comparison](https://hatcher.host/opensource/ci/demo.html) with 24 synthetic runs. For **web**, compare attempt 2 with 3 to see the review change. Choose **worker** for opposite outcomes with identical recorded inputs, or **parser** for a different image, toolchain and dependency tree. Expand any short hash to read it in full.

[![Three recorded inputs differ between a passing and a failing attempt on the same parser revision](comparison.png)](https://hatcher.host/opensource/ci/demo.html)

**Compare attempts** groups retained runs by project, branch identity, PR number when present and full commit. It starts with the latest pair. Pick any earlier and later run within that group. The comparison uses all retained attempts independently of the table filters. Attempt numbers are relative to that retained history. A matching fingerprint cannot prove flakiness. Timing, CPU pressure or other unmeasured inputs could still explain the result.

## Explore without installing a worker

On Linux, use Python 3.10+ and a new output directory. Both commands work without sudo.

```sh
python3 hatcher-ci demo --output ./sample-ci
python3 hatcher-ci doctor
```

Open `sample-ci/index.html` offline to explore 24 synthetic runs. The demo reads no worker state and contacts no services. **doctor** checks Linux, Python, the Docker executable and socket, cgroup v2 and systemd. A missing prerequisite returns exit code 1. It does not start Docker or prove that a container can run. Use the existing **probe** on the installed worker to check isolation.

On the [live dashboard](https://hatcher.host/opensource/ci/), follow a PR number or commit, filter by project, result and inclusive UTC dates, and compare the latest 40 measured test durations. The pass rate counts all matching attempts, including retries. **Mixed** marks a revision with both results in the retained history of the same project and source (branch or PR number). Check the worker logs before diagnosing a flaky test. Infrastructure changes can produce the same pattern.

The table and status cards work without JavaScript. For interactive controls on a site with a strict Content Security Policy, allow only the SHA-256 hash of the generated inline script. Recheck that hash on upgrade.

## What goes into a fingerprint?

Each attempt records the pinned image digest and SHA-256 hashes of the controller and project configuration. A separate offline probe reads Node, npm and Python versions from the same image before the test. It has no checkout and adds up to 20 seconds outside the test duration. Missing measurements appear as dashes. Earlier history stays readable. Only runs with recorded evidence can establish a match.

To attach operator evidence, supply the exact patch you reviewed and, optionally, a stable snapshot of the resolved dependency tree used for the test. For npm this can be the output of **npm ls --all --json** from a trusted matching build. A committed lockfile alone cannot tell you what was installed.

~~~sh
sudo hatcher-ci attest docs --sha "$COMMIT" --reviewer alex \
  --diff /trusted/review.patch --tree /trusted/resolved.json \
  --config-commit "$CONFIG_COMMIT"
sudo hatcher-ci run docs
~~~

Use full lowercase commit IDs. Omit **--config-commit** when the configuration has no Git revision. For a PR include **--pr 42** on the attestation and allow the next eligible PR poll. The note applies to this project, source, SHA and policy only. The worker stores the reviewer's declared handle, UTC time and file hashes in private state. It does not keep copies of the files. A new note replaces the current one and previous recorded attempts keep their own copy. This operator record is self-reported and grants no permission to run code. Fork approval still requires the separate approval file below.

The public comparison includes versions, digests and the optional configuration commit ID. It omits reviewer identities, file paths, commands, raw diffs and logs. Only provide a configuration revision you can publish. Protect the worker state and review files. A new controller, configuration, image or review record invalidates the previous successful cache entry.

## Project configuration

Review the example [.hatcher-ci.yml](.hatcher-ci.yml) before importing it. Use a trusted operator copy, separate from any PR checkout. Import once with **sudo hatcher-ci add PROJECT --config /trusted/.hatcher-ci.yml**. The importer accepts a flat branch, test and pull_requests mapping with plain or JSON-quoted strings. Use full-line comments. Nested YAML, anchors and multiline values are unsupported. Subsequent edits belong in /etc/hatcher-ci/projects/PROJECT.json.

* **off** checks the configured branch only.
* **reviewed** also checks same-repository PRs. For a fork, review the exact head and put its full lowercase SHA in /etc/hatcher-ci/projects/PROJECT-pr-N.approved on the worker. A new push requires another review. The workflow tests the head, not a synthetic merge.
* **all** automatically includes forks. Use only on a dedicated, disposable worker suitable for untrusted code. Docker containers share the host kernel. Keep this mode off shared production hosts.

Polling samples the first 50 recently updated open PRs targeting the configured branch every 20 minutes, with up to three uncached attempts per project in each poll. Public API limits may delay checks. The command comes from operator configuration. Tests run without network access, mounts or credentials.

The static dashboard and per-project SVG badges are generated under /var/lib/hatcher-ci/dashboard. To publish a subset, create a separate empty directory and run **sudo hatcher-ci dashboard --output /var/www/ci PROJECT OTHER** after each check. Serve only that directory. Badges describe the latest branch attempt. The dashboard keeps 500 attempts across the worker. Run history shows elapsed time in seconds for the test phase (including failed tests), excluding polling and fetching. A dash indicates no recorded test duration, such as an older entry or a failure before testing. Run history excludes commands and log output. Never serve the state directory.

### Optional Telegram alerts

Create a private bot and choose a chat. Store its token and numeric chat ID in separate root-only files /etc/hatcher-ci/telegram-token and /etc/hatcher-ci/telegram-chat. Enable **hatcher-ci-notify.timer** with systemctl only after authorizing delivery. The optional service sends the project name, short SHA and failure type to Telegram. On first enable it considers existing failure records too. Success resets duplicate suppression. Disable the timer to stop alerts. No credentials enter test containers.

## Try it

Use a dedicated Linux worker with systemd 252+, cgroup v2, rootful Docker Engine on the default socket, Bash, Git and Python 3.10+. Review the installer and scripts before running them with elevated privileges. The installer pulls the pinned Node 24 Debian image, checks its isolation and enables the timer. It refuses to overwrite an existing installation.

```sh
git clone https://github.com/HatcherLabs/hatcher-ci.git
cd hatcher-ci
sudo bash install.sh HatcherLabs agent-skills hatcher-relay
sudo hatcher-ci run
sudo hatcher-ci status
```

For your own repositories replace HatcherLabs with the GitHub owner and supply the repository names. Each installation monitors one owner. Use only the owner argument to start with an empty list. Add another project at any time.

```sh
sudo hatcher-ci add my-tool --branch main --test 'node --test && npm run demo'
sudo hatcher-ci logs my-tool
sudo hatcher-ci run my-tool --force
sudo hatcher-ci probe
systemctl list-timers hatcher-ci.timer
```

The default command is `npm test`. Git, Node.js 24, npm and Python 3 are available inside the image. No package installation runs before your command. Choose tests with everything they need already present. To test Hatcher CI itself on an installation for HatcherLabs use `sudo hatcher-ci add hatcher-ci --test 'python3 -B -m unittest discover -s tests'`.

## Optional commit statuses

The publisher requires GitHub CLI at /usr/bin/gh. Create a fine-grained GitHub token limited to the intended repositories with **Commit statuses** read and write access. Keep it on the worker. Put the token alone in a root-owned file, outside the checkout. Use an editor so the token stays out of shell history.

```sh
sudo install -m 600 /dev/null /etc/hatcher-ci/github-token
sudoedit /etc/hatcher-ci/github-token
sudo systemctl enable --now hatcher-ci-status.path hatcher-ci-status.timer
sudo systemctl start hatcher-ci-status.service
sudo journalctl -u hatcher-ci-status.service -n 20
```

The first command creates an empty file for initial setup. For rotation edit the existing file. The publisher runs as a separate dynamic systemd user, reads the credential with LoadCredential and calls GitHub through gh. Test containers receive no token. Only the status, context and a fixed description are sent on the tested SHA. The publisher reconciles pending, success, failure and error results with GitHub and retries unconfirmed updates. Existing checks may still affect the combined result.

## Operations and boundaries

- A networked container fetches a shallow Git repository. The test container checks out the pinned SHA without networking, host mounts or a Docker socket. It runs under UID 65534 with a read-only root filesystem, a 256 MiB temporary directory, 768 MiB RAM, one CPU and 96 tasks. The test timeout is five minutes. The Git archive must be under 96 MiB. Containers share the worker kernel. Keep this worker separate from sensitive workloads.
- Branch polling can skip intermediate commits. Successful revisions are cached by repository, commit, configuration, test script and image. A failed command is retried at the next poll. The latest 64 KiB of output per project stays under /var/lib/hatcher-ci. Confirmed final outbox records and stale PR receipts expire after 30 days. Pending and unconfirmed deliveries are retained. The publisher removes old orphaned confirmations.
- Edit /etc/hatcher-ci/projects/PROJECT.json to change a command or branch. Rename a file to end in .disabled to pause one project. To stop scheduling use `sudo systemctl disable --now hatcher-ci.timer hatcher-ci-status.path hatcher-ci-status.timer`. Let any running check finish. This preserves project files and history.
- Use `python3 -B -m unittest discover -s tests` for offline tests from the checkout. These tests simulate GitHub and Docker. Use `sudo hatcher-ci probe` and a run on a trusted public repository to test the actual worker. Review and update the pinned image as part of worker maintenance.

[MIT license](LICENSE) · [GitHub commit statuses](https://docs.github.com/en/rest/commits/statuses)
