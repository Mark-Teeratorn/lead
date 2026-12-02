#!/usr/bin/env python3
"""Reasoning text and plan-length classes on the same-input replay (post hoc, descriptive).

Question 1 (reasoning): the frozen language model writes a reasoning sentence before the action expert is called. Is the
sentence the same for all fine-tuned checkpoints on the same state, and does the stay-put share follow the kind of
sentence or the checkpoint?
Question 2 (sampler): the deployed sampler integrates the flow in eight Euler steps with four evaluations of the expert;
a coarse integration can pull samples toward the conditional mean, between "stay put" and "start moving". How often
does each checkpoint return a plan between the two classes, against the demonstrator's futures on the same states?

Input: outputs/same_input/<name>.jsonl (384 states at 0.5 m/s or less, 16 plans each; field cot = reasoning sentence of
each plan, field future_path_m = path length of the demonstrator's 6.4 s future). Plan classes as in Section 3.2 of
the paper: stays put L < 0.64 m, starts moving L >= 2.0 m, in between otherwise.
Sentence classes (rule written before the values were computed): "go" if the sentence starts with accelerate, proceed,
continue, go, resume, start, move, drive, turn, change lane, merge, nudge or follow; otherwise "stop/hold" if it contains
the word stop, stopped, wait, yield, remain or hold; otherwise "other" (e.g. "Keep distance to the lead vehicle").
Fine-tuning sets: low-speed class counts from docs/provenance/decoupling_dataset_composition.json (Table 1).
Output: docs/provenance/reasoning_sampler_analysis.json
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "outputs/same_input"
OUT = ROOT / "docs/provenance/reasoning_sampler_analysis.json"
CHECKPOINTS = {"Golden-6400-Full": "Balanced-6400", "Flooded-6400-Matched-Full": "Hazard-heavy-6400",
               "Balanced-6400-Full": "Decoupling-6400", "Base": "Base"}   # file names keep the dataset names
STAY, START = 0.64, 2.0


def sentence_class(t):
    t = t.lower().strip()
    if re.match(r"(accelerate|proceed|continue|go |resume|start|move|drive|turn|change lane|merge|nudge|follow)", t):
        return "go"
    if re.search(r"\b(stop|stopped|wait|yield|remain|hold)\b", t):
        return "stop/hold"
    return "other"


def plan_class(L):
    return "stays put" if L < STAY else ("starts moving" if L >= START else "in between")


def shares(Ls):
    n = len(Ls)
    return {"plans": n, **{c: 100.0 * sum(plan_class(x) == c for x in Ls) / n for c in ("stays put", "in between", "starts moving")}}


def main():
    recs = {k: {json.loads(line)["state"]: json.loads(line) for line in open(SRC / f"{k}.jsonl")} for k in CHECKPOINTS}
    states = sorted(recs["Golden-6400-Full"])
    assert all(sorted(r) == states for r in recs.values())
    fine = [k for k in CHECKPOINTS if k != "Base"]
    cot = {s: recs["Golden-6400-Full"][s]["cot"] for s in states}
    one_sentence_per_state = all(len(set(cot[s])) == 1 for s in states)
    identical = sum(all(recs[k][s]["cot"] == cot[s] for k in fine) for s in states)
    identical_with_base = sum(recs["Base"][s]["cot"] == cot[s] for s in states)
    cls = {s: sentence_class(cot[s][0]) for s in states}
    out = {"states": len(states), "plans_per_state": 16,
           "all_16_samples_share_one_sentence": one_sentence_per_state,
           "states_with_identical_sentence_in_all_three_fine_tuned": identical,
           "states_with_identical_sentence_fine_tuned_and_base": identical_with_base,
           "distinct_sentences": len({cot[s][0] for s in states}),
           "states_per_sentence_class": {c: sum(v == c for v in cls.values()) for c in ("stop/hold", "other", "go")},
           "plan_classes_by_sentence_class_pct": {}, "plan_classes_all_states_pct": {},
           "demonstrator_future_classes_pct": None}
    for k, name in CHECKPOINTS.items():
        out["plan_classes_all_states_pct"][name] = shares([x for s in states for x in recs[k][s]["L"]])
        out["plan_classes_by_sentence_class_pct"][name] = {
            c: shares([x for s in states if cls[s] == c for x in recs[k][s]["L"]]) for c in ("stop/hold", "other", "go")}
    fut = [recs["Golden-6400-Full"][s]["future_path_m"] for s in states]
    out["demonstrator_future_classes_pct"] = shares(fut)
    out["demonstrator_future_classes_pct"]["plans"] = len(fut)
    out["demonstrator_by_sentence_class_pct"] = {
        c: shares([recs["Golden-6400-Full"][s]["future_path_m"] for s in states if cls[s] == c]) for c in ("stop/hold", "other", "go")}
    comp = json.loads((ROOT / "docs/provenance/decoupling_dataset_composition.json").read_text())["sets"]
    out["fine_tuning_sets_low_speed_classes_pct"] = {
        name: {"low_speed_samples": comp[k]["low_speed_n"],
               "stays put": 100.0 * comp[k]["low_speed_stays_put_n"] / comp[k]["low_speed_n"],
               "in between": 100.0 * comp[k]["low_speed_between_n"] / comp[k]["low_speed_n"],
               "starts moving": 100.0 * comp[k]["low_speed_starts_n"] / comp[k]["low_speed_n"]}
        for k, name in (("golden_6400", "Balanced"), ("flooded_6400", "Hazard-heavy"), ("floodedgroups_balanced_6400", "Decoupling"))}
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
