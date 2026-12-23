# Trend V3 daily report entry point

`generate.py` uses verified report evidence to build opening groups and
candidate data for paper trading. It can publish the report or prepare lists
of instruments for collection.

| Command | Result |
| --- | --- |
| `publish-report` | Publishes a report revision and saves its verified evidence. |
| `favorite-targets` | Builds the list of instruments for favorites collection. |
| `held-exit-targets` | Lists open positions that need exit evidence. |
| Default (`build_input`) | Rebuilds the opening groups from verified inputs and saves a separate HTML file and audit data. Omit the subcommand to use this mode. |

From the `services/trend_v3` directory, use the following commands to show
the arguments for each mode:

```sh
python report_entry/generate.py --service-dir . publish-report --help
python report_entry/generate.py --service-dir . favorite-targets --help
python report_entry/generate.py --service-dir . held-exit-targets --help
python report_entry/generate.py --service-dir . --help
```

Set `--service-dir` to the Trend V3 service directory in the same release
as `generate.py`. The entry point loads its companion modules from the
directory that contains `generate.py`. It loads `trend_v3` from `src` and
the daily report modules from `.agents/skills/trend-v3-daily-report`, both
under `--service-dir`. It checks that the modules come from these directories.

Keep credentials, account settings, and operator trading rules in your local
configuration and records. Keep these files and private report evidence
outside this repository.
