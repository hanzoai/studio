# Pytest Unit Tests

## Install test dependencies

Install the runtime requirements (CPU or GPU PyTorch) along with the unit-test extras:

```bash
pip install -r requirements.txt -r tests-unit/requirements.txt
```

For CPU-only local runs without CUDA:

```bash
pip install -r requirements.txt -r tests-unit/requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
```

## Run tests
`pytest tests-unit/`
