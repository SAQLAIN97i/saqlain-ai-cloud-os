# Testing

## Local unit tests

Run the standard-library test suite from the repository root:

```bash
python -m unittest discover -s tests -v
```

## GitHub Actions

The `Python tests` workflow runs the same command on pushes to `main` and pull requests targeting `main`. Check the Actions tab for the latest result.

These tests cover only the framework-neutral Telegram update handler. They do not prove that a Telegram webhook is deployed or that Telegram Serverless supports the required runtime.
