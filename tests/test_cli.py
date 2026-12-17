"""Tests for creating and running a user-defined scenario from the CLI."""

import json

from biaschain.cli import main
from biaschain.scenario import load_scenario


def test_init_default_scenario_can_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert main(["init"]) == 0

    scenario = load_scenario(tmp_path / "scenario.yaml")
    assert scenario.data.source == "synthetic"
    assert scenario.execution.backend == "python"
    assert scenario.neighbourhood.n_total == 10
    assert scenario.neighbourhood.n_solar_households == 4
    assert scenario.neighbourhood.start_date == scenario.neighbourhood.end_date

    assert main(["run"]) == 0
    output_dir = tmp_path / "outputs" / "scenario"
    summary = json.loads((output_dir / "run_summary.json").read_text(encoding="utf-8"))
    assert summary["runs"][0]["conservation_verified"] is True
    assert (output_dir / "periods_seed_42.csv").is_file()


def test_run_missing_default_scenario_suggests_init(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    assert main(["run"]) == 1
    assert "Run biaschain init to create scenario.yaml." in capsys.readouterr().err


def test_init_interactive_writes_custom_settings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    csv_path = tmp_path / "ausgrid.csv"
    csv_path.touch()
    answers = iter(["12", "5", "3", "ausgrid", "ausgrid.csv", "anvil", "anchoring, loss_aversion", "0.4", "2.5"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    path = tmp_path / "scenarios" / "my-neighbourhood.yaml"
    assert main(["init", str(path), "--interactive"]) == 0

    scenario = load_scenario(path)
    assert scenario.name == "my-neighbourhood"
    assert scenario.neighbourhood.n_solar_households == 5
    assert scenario.neighbourhood.n_non_solar_households == 7
    assert scenario.neighbourhood.end_date.isoformat() == "2012-12-03"
    assert scenario.data.source == "ausgrid"
    assert scenario.data.raw_csv_path == str(csv_path)
    assert scenario.execution.backend == "anvil"
    assert scenario.population[0].biases.anchoring_w == 0.4
    assert scenario.population[0].biases.loss_aversion_lambda == 2.5


def test_init_rejects_invalid_settings(tmp_path, monkeypatch, capsys):
    answers = iter(["10", "20", "", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    path = tmp_path / "invalid.yaml"

    assert main(["init", str(path), "--interactive"]) == 1
    assert "number of solar households" in capsys.readouterr().err
    assert not path.exists()


def test_init_preserves_existing_file(tmp_path, capsys):
    path = tmp_path / "scenario.yaml"
    path.write_text("existing scenario\n", encoding="utf-8")

    assert main(["init", str(path)]) == 1
    assert "already exists" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == "existing scenario\n"
