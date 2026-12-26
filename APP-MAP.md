# eyecanndy-studio · Açık video üretim motoru ve atlas

**Başlangıç**

[README.md](./README.md) · [pyproject.toml](./pyproject.toml) · [atlas/README.md](./atlas/README.md)

**Çalışma alanı**

[eyecanndy/__main__.py](./eyecanndy/__main__.py) · [eyecanndy/core.py](./eyecanndy/core.py) · [eyecanndy/autoplan.py](./eyecanndy/autoplan.py) · [eyecanndy/build.py](./eyecanndy/build.py) · [eyecanndy/atlas_bridge.py](./eyecanndy/atlas_bridge.py) · [atlas/techniques.json](./atlas/techniques.json) · [skills/eyecanndy-studio/SKILL.md](./skills/eyecanndy-studio/SKILL.md)

**Kontroller**

[tests/test_core_and_elements.py](./tests/test_core_and_elements.py) · [tests/test_atlas_and_studio.py](./tests/test_atlas_and_studio.py) · [tests/test_render_contract.py](./tests/test_render_contract.py) · [tests/test_atlas_contract.py](./tests/test_atlas_contract.py) · [tests/test_public_hygiene.py](./tests/test_public_hygiene.py)

**Görev haritası**

| Görev | Giriş | Uygulama | Test |
| --- | --- | --- | --- |
| CLI ve zaman çizelgesi üretimi | [eyecanndy/__main__.py](./eyecanndy/__main__.py) | [eyecanndy/core.py](./eyecanndy/core.py) | [tests/test_core_and_elements.py](./tests/test_core_and_elements.py) |
| Teknik atlası eşleme ve beceri | [atlas/README.md](./atlas/README.md) | [eyecanndy/atlas_bridge.py](./eyecanndy/atlas_bridge.py) | [tests/test_atlas_and_studio.py](./tests/test_atlas_and_studio.py) |
| Otomatik planlama ve derleme | [eyecanndy/autoplan.py](./eyecanndy/autoplan.py) | [eyecanndy/build.py](./eyecanndy/build.py) | [tests/test_render_contract.py](./tests/test_render_contract.py) |
| Bitmiş videoyu denetleme | [docs/API.md](./docs/API.md) | [eyecanndy/qc.py](./eyecanndy/qc.py) | [tests/test_qc_cli.py](./tests/test_qc_cli.py) |
| Belgeler ve başka programlarla kullanım | [docs/INTEGRATION.md](./docs/INTEGRATION.md) | [scripts/option_tables.py](./scripts/option_tables.py) | [tests/test_documents.py](./tests/test_documents.py) |
