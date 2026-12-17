# Project Workspace

This source release contains the owner dashboard, research engine and private reporting jobs. Upstox supplies quotes and candles. The application has no order execution route. When a price or session cannot be verified, the dashboard shows WAIT.

The intraday view uses completed five-minute bars. Early checks begin at 09:20 IST, confirmed opening-range checks begin at 09:35 and new entries end at 14:30. The delivery view uses completed daily and weekly bars. Price thresholds and simulated outcomes are research measures. See [Research controls](RESEARCH_GUIDE.md) for the exact definitions.

## Running checks

Use Python 3.12 and Node.js 24.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests
node --test ops/test-owner-view.mjs ops/opening-backup/worker.test.mjs share-key/test-*.mjs
```

The repository contains no live accounts, personal reports or trading history. The automated tests use synthetic inputs. See [Deployment](DEPLOYMENT.md) for the private installation.
