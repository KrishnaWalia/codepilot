# Contributing

1. Fork the repository and create a feature branch.
2. Install development dependencies: `pip install -e ".[dev]"`.
3. Run `pytest`.
4. Keep provider logic separate from agent orchestration.
5. Add tests for new tools and security boundaries.
6. Never commit credentials, `.env` files, user data or real project secrets.
7. Submit a pull request describing the change and its tests.
