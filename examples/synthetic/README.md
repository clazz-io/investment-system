# Synthetic Fixtures

All trades, prices, names, classifications and amounts here are invented for
software verification. Numeric instrument codes only exercise the importer.
They are not market data or trading recommendations.

Run `python scripts/demo.py` from the repository root after installation. Every
run creates a separate database under the ignored `data/demo/` directory.
The demonstration uses `in_sample`; it is not forward evidence. The
`state_verified` and `verification_status` fields apply only to these fixtures.
Never copy these verification labels onto unchecked real-account inputs.
