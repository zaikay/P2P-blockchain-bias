"""Tests for creating, validating, and running a user-defined scenario from the CLI."""

import json

import pytest
import yaml

from biaschain.cli import main
from biaschain.scenario import load_scenario


def test_version_displays_installed_package_version(monkeypatch, capsys):
    monkeypatch.setattr("biaschain.cli.version", lambda name: "1.2.3")

    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])

    assert exit_info.value.code == 0
    assert capsys.readouterr().out == "biaschain 1.2.3\n"


def test_init_default_scenario_can_run(tmp_path, monkeypatch, caplog, capsys):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "scenario.yaml"
    prompts = []

    def accept_default(prompt):
        assert not path.exists()
        prompts.append(prompt)
        return ""

    monkeypatch.setattr("builtins.input", accept_default)

    assert main(["init"]) == 0

    scenario = load_scenario(path)
    assert any("Number of households [10]" in prompt for prompt in prompts)
    assert any("Enable trading with the electricity grid (yes/no) [yes]" in prompt for prompt in prompts)
    assert any("Number of household groups [1]" in prompt for prompt in prompts)
    assert scenario.market.grid_enabled is True
    assert scenario.data.source == "synthetic"
    assert scenario.execution.backend == "python"
    assert scenario.neighbourhood.n_total == 10
    assert scenario.neighbourhood.n_solar_households == 4
    assert scenario.neighbourhood.start_date == scenario.neighbourhood.end_date
    assert len(scenario.population) == 1
    assert scenario.population[0].biases.loss_aversion_lambda == 1.0

    capsys.readouterr()
    assert main(["run"]) == 0
    output_dir = tmp_path / "outputs" / "scenario"
    summary = json.loads((output_dir / "run_summary.json").read_text(encoding="utf-8"))
    assert summary["runs"][0]["conservation_verified"] is True
    assert (output_dir / "periods_seed_42.csv").is_file()
    assert json.loads(capsys.readouterr().out) == summary
    assert "Run 1/1 with seed 42." in caplog.messages
    assert "Day 1/1 (2012-12-01) started." in caplog.messages
    assert "Day 1/1 completed (48 periods)." in caplog.messages
    assert f"Results saved in {output_dir}" in caplog.messages


def test_run_missing_default_scenario_suggests_init(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    assert main(["run"]) == 1
    assert "Run biaschain init to create scenario.yaml." in capsys.readouterr().err


def test_validate_default_scenario_without_running(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--defaults"]) == 0
    capsys.readouterr()

    assert main(["validate"]) == 0
    assert "Valid scenario file scenario.yaml" in capsys.readouterr().out
    assert not (tmp_path / "outputs").exists()


@pytest.mark.parametrize(
    ("section", "field", "value", "message"),
    [
        ("market", "retail_price_aud_per_kwh", 0.04, "feed_in_tariff"),
        ("market", "min_offer_energy_kwh", 0, "min_offer_energy_kwh"),
        ("neighbourhood", "start_date", "bad-date", "bad-date"),
        ("neighbourhood", "n_solar_households", 0, "at least 1 with solar panels"),
    ],
)
def test_validate_rejects_invalid_settings(tmp_path, capsys, section, field, value, message):
    path = tmp_path / "invalid.yaml"
    assert main(["init", str(path), "--defaults"]) == 0
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw[section][field] = value
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    assert main(["validate", str(path)]) == 1
    assert message in capsys.readouterr().err


def test_validate_reports_yaml_syntax_error(tmp_path, capsys):
    path = tmp_path / "broken.yaml"
    path.write_text("market: [\n", encoding="utf-8")

    assert main(["validate", str(path)]) == 1
    assert "Invalid scenario" in capsys.readouterr().err


def test_validate_checks_project_relative_ausgrid_csv(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    project = tmp_path / "project"
    path = project / "configs" / "ausgrid.yaml"
    assert main(["init", str(path), "--defaults"]) == 0
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["data"] = {"source": "ausgrid", "raw_csv_path": "ausgrid.csv"}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    assert main(["validate", str(path)]) == 1
    assert "Ausgrid CSV not found" in capsys.readouterr().err

    (project / "ausgrid.csv").touch()
    assert main(["validate", str(path)]) == 0


def test_init_interactive_writes_custom_settings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    csv_path = tmp_path / "ausgrid.csv"
    csv_path.touch()
    answers = {
        "Number of households": "12",
        "Households with solar panels": "5",
        "Start date": "2012-12-02",
        "Number of days": "3",
        "Data source": "ausgrid",
        "Trading interval": "60min",
        "Ausgrid CSV path": "ausgrid.csv",
        "Enable trading with the electricity grid": "no",
        "Local price rule": "fixed",
        "Fixed local price": "0.20",
        "Number of household groups": "2",
        "Group 1 name": "prudents",
        "Group 1 share": "50",
        "Group 1 profile": "custom",
        "Group 1 biases": "anchoring, loss_aversion",
        "Anchoring weight": "0.4",
        "Loss aversion multiplier": "2.5",
        "Group 2 name": "rationnels",
        "Simulation backend": "anvil",
        "Simulation seeds": "4, 16",
    }
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: next((answer for label, answer in answers.items() if prompt.startswith(label + " ")), ""),
    )

    path = tmp_path / "scenarios" / "my-neighbourhood.yaml"
    assert main(["init", str(path)]) == 0

    scenario = load_scenario(path)
    assert scenario.name == "my-neighbourhood"
    assert scenario.neighbourhood.n_solar_households == 5
    assert scenario.neighbourhood.n_non_solar_households == 7
    assert scenario.neighbourhood.end_date.isoformat() == "2012-12-04"
    assert scenario.data.source == "ausgrid"
    assert scenario.data.slot_minutes == 60
    assert scenario.data.raw_csv_path == str(csv_path)
    assert scenario.market.grid_enabled is False
    assert scenario.market.pricing_mode == "fixed"
    assert scenario.market.fixed_price_aud_per_kwh == 0.20
    assert scenario.execution.backend == "anvil"
    assert scenario.execution.seeds == [4, 16]
    assert [cohort.name for cohort in scenario.population] == ["prudents", "rationnels"]
    assert [cohort.share for cohort in scenario.population] == [0.5, 0.5]
    assert scenario.population[0].biases.anchoring_w == 0.4
    assert scenario.population[0].biases.loss_aversion_lambda == 2.5


def test_init_group_profiles_are_used_in_simulation(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    answers = {
        "Number of household groups": "3",
        "Group 1 name": "economies",
        "Group 2 name": "prudence",
        "Group 2 share": "30",
        "Group 2 profile": "loss_aversion",
        "Loss aversion multiplier": "3",
        "Group 3 name": "habitudes",
        "Group 3 profile": "status_quo",
    }
    first_group_shares = iter(["100", "50"])

    def choose(prompt):
        if prompt.startswith("Group 1 share "):
            return next(first_group_shares)
        return next((answer for label, answer in answers.items() if prompt.startswith(label + " ")), "")

    monkeypatch.setattr("builtins.input", choose)

    assert main(["init"]) == 0
    assert "below 100" in capsys.readouterr().err
    scenario = load_scenario("scenario.yaml")
    assert [cohort.share for cohort in scenario.population] == [0.5, 0.3, 0.2]
    assert scenario.population[1].biases.loss_aversion_lambda == 3.0
    assert scenario.population[2].biases.status_quo_threshold_aud == 1.5

    assert main(["run"]) == 0
    run, = json.loads(capsys.readouterr().out)["runs"]
    assert run["households_by_group"] == {"economies": 5, "prudence": 3, "habitudes": 2}
    assert run["conservation_verified"]


def test_init_rejects_invalid_settings(tmp_path, monkeypatch, capsys):
    answers = iter(["10", "20"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    path = tmp_path / "invalid.yaml"

    assert main(["init", str(path), "--interactive"]) == 1
    assert "number of solar households" in capsys.readouterr().err
    assert not path.exists()


def test_init_cancellation_leaves_the_directory_empty(tmp_path, monkeypatch, capsys):
    def cancel(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", cancel)
    path = tmp_path / "cancelled.yaml"

    assert main(["init", str(path)]) == 1
    assert "Scenario creation cancelled" in capsys.readouterr().err
    assert not path.exists()


def test_init_preserves_existing_file(tmp_path, capsys):
    path = tmp_path / "scenario.yaml"
    path.write_text("existing scenario\n", encoding="utf-8")

    assert main(["init", str(path)]) == 1
    assert "already exists" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == "existing scenario\n"
