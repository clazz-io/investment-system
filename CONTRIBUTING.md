# Development

Use Python 3.11-3.13 on macOS/Linux, or Linux in WSL2. Keep the checkout on a
local filesystem. Install using `python -m pip install -e .` in a virtualenv.

```bash
python -m unittest discover -s tests -v
python scripts/demo.py
git add .
python scripts/check_repository.py
git diff --cached
```

Test fixtures must be synthetic. Tests must not depend on a parent vault,
real account, network service, current working directory or machine-specific
Python path. The default suite is stdlib `unittest`, not pytest.

Before changing a rule, record its hypothesis, version, as-of evidence and
validation plan. Do not silently change `config/rules-v1.json` to fit past
profits. Introduce a new version when rule semantics change. Preserve explicit
unknown/incomplete states and human approval for rule promotion.

The CI workflow covers macOS/Linux and Python 3.11, 3.12, 3.13. Its configured
matrix is not evidence of passing until GitHub actually executes it.

Never put real exports, filled journal templates, personal research notes,
screenshots, private reports or backups in tracked directories. Do not add an
open-source license without the owner's decision. See [data policy](docs/local-data.md).
