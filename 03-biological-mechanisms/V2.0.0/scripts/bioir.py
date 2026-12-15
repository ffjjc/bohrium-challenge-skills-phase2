"""BioIR: internal evidence-bound semantic model for biological mechanism figures.

This is an internal representation owned by this Skill.  It is deliberately NOT
the official output_contract: the runtime contract is read from the actual case
material by contract_adapter.py and the two are never conflated.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


def _known(raw: Dict[str, Any], cls: type) -> Dict[str, Any]:
    """Keep only fields the dataclass declares, so older or extended models load."""
    names = set(getattr(cls, "__dataclass_fields__", {}))
    return {k: v for k, v in raw.items() if k in names}

ENTITY_TYPES = (
    "gene", "protein", "complex", "family", "small_molecule", "cell_type",
    "compartment", "process", "phenotype", "unknown",
)
REL_TYPES = (
    "activation", "inhibition", "binding", "dissociation", "phosphorylation",
    "dephosphorylation", "ubiquitination", "recruitment", "transport",
    "expression_regulation", "modification", "association", "stabilization",
    "requirement", "unknown",
)
# Relations that state a regulatory polarity.  Modification / binding events are
# intentionally excluded: phosphorylation does not by itself mean activation.
POLAR_RELATIONS = ("activation", "inhibition", "expression_regulation")
EFFECTS = ("positive", "negative", "neutral", "unknown", "negated", "not_required")
CONFIDENCE = ("asserted", "inferred", "uncertain", "negated")
MODALITIES = ("asserted", "conditional", "hedged", "negated", "not_required",
              "unknown", "unsupported")
MEMBRANE_ASSOCIATIONS = ("transmembrane", "peripheral", "associated", "recruited")


@dataclass
class Evidence:
    id: str
    file: str
    locator: str
    quote: str = ""
    confidence: str = "asserted"
    supports: str = ""          # the specific proposition this evidence backs
    conditions: List[str] = field(default_factory=list)
    reviewed: str = ""          # "", "agent_reviewed", "structure_only", "unresolved"
    review_note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Entity:
    id: str
    name: str
    type: str = "unknown"
    species: str = ""
    aliases: List[str] = field(default_factory=list)
    state: str = ""
    compartment: str = ""
    evidence: List[str] = field(default_factory=list)
    uncertain: bool = False
    note: str = ""
    members: List[str] = field(default_factory=list)        # for complex entities
    membrane_association: str = ""                          # transmembrane/peripheral/...

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Interaction:
    id: str
    src: str
    tgt: str
    type: str = "unknown"
    directed: bool = True
    effect: str = "unknown"
    evidence: List[str] = field(default_factory=list)
    conditions: List[str] = field(default_factory=list)
    uncertain: bool = False
    mediator: str = ""
    negated: bool = False
    modality: str = "asserted"
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Compartment:
    id: str
    name: str
    parent: str = ""
    membrane: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DataMapping:
    id: str
    entity: str
    metric: str
    value: Optional[float] = None
    unit: str = ""
    group: str = ""
    timepoint: str = ""
    signif: str = ""
    source: str = ""
    transform: str = "none"
    channel: str = "fill"
    encoding_value: str = ""
    missing: bool = False
    source_verified: bool = False
    source_note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class UncertaintyRecord:
    id: str
    scope: str
    kind: str
    detail: str
    action: str = "marked_in_figure"
    evidence: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BioIR:
    case_id: str = ""
    mode: str = "generate"
    title: str = ""
    entities: List[Entity] = field(default_factory=list)
    interactions: List[Interaction] = field(default_factory=list)
    compartments: List[Compartment] = field(default_factory=list)
    evidence: List[Evidence] = field(default_factory=list)
    data_mappings: List[DataMapping] = field(default_factory=list)
    uncertainties: List[UncertaintyRecord] = field(default_factory=list)
    drawing_constraints: Dict[str, Any] = field(default_factory=dict)
    edit_operations: List[Dict[str, Any]] = field(default_factory=list)
    extraction_notes: List[str] = field(default_factory=list)
    task_requirements: List[Dict[str, Any]] = field(default_factory=list)
    semantic_review: Dict[str, Any] = field(default_factory=dict)
    unresolved: List[Dict[str, Any]] = field(default_factory=list)

    # ---------- lookup helpers ----------
    def entity(self, eid: str) -> Optional[Entity]:
        for e in self.entities:
            if e.id == eid:
                return e
        return None

    def by_name(self, name: str) -> List[Entity]:
        low = name.strip().lower()
        return [e for e in self.entities
                if e.name.strip().lower() == low or low in [a.strip().lower() for a in e.aliases]]

    def add_evidence(self, ev: Evidence) -> str:
        self.evidence.append(ev)
        return ev.id

    # ---------- serialisation ----------
    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": "biopath-bioir/v1",
            "note": "Internal semantic model of BioPath-Skill. Not an official output contract.",
            "case_id": self.case_id,
            "mode": self.mode,
            "title": self.title,
            "compartments": [c.to_dict() for c in self.compartments],
            "entities": [e.to_dict() for e in self.entities],
            "interactions": [i.to_dict() for i in self.interactions],
            "evidence": [e.to_dict() for e in self.evidence],
            "data_mappings": [d.to_dict() for d in self.data_mappings],
            "uncertainties": [u.to_dict() for u in self.uncertainties],
            "drawing_constraints": self.drawing_constraints,
            "edit_operations": self.edit_operations,
            "extraction_notes": self.extraction_notes,
            "task_requirements": self.task_requirements,
            "semantic_review": self.semantic_review,
            "unresolved": self.unresolved,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BioIR":
        ir = cls(
            case_id=data.get("case_id", ""),
            mode=data.get("mode", "generate"),
            title=data.get("title", ""),
            drawing_constraints=data.get("drawing_constraints", {}) or {},
            edit_operations=data.get("edit_operations", []) or [],
            extraction_notes=data.get("extraction_notes", []) or [],
            task_requirements=data.get("task_requirements", []) or [],
            semantic_review=data.get("semantic_review", {}) or {},
            unresolved=data.get("unresolved", []) or [],
        )
        for c in data.get("compartments", []) or []:
            ir.compartments.append(Compartment(**c))
        for e in data.get("entities", []) or []:
            ir.entities.append(Entity(**_known(e, Entity)))
        for i in data.get("interactions", []) or []:
            ir.interactions.append(Interaction(**_known(i, Interaction)))
        for e in data.get("evidence", []) or []:
            ir.evidence.append(Evidence(**_known(e, Evidence)))
        for d in data.get("data_mappings", []) or []:
            ir.data_mappings.append(DataMapping(**_known(d, DataMapping)))
        for u in data.get("uncertainties", []) or []:
            ir.uncertainties.append(UncertaintyRecord(**_known(u, UncertaintyRecord)))
        return ir

    def write(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2, ensure_ascii=False)

    # ---------- structural validation ----------
    def validate(self) -> List[Dict[str, str]]:
        issues: List[Dict[str, str]] = []

        def add(code: str, severity: str, message: str, ref: str = "") -> None:
            issues.append({"code": code, "severity": severity, "message": message, "ref": ref})

        seen = set()
        ev_ids = {e.id for e in self.evidence}
        comp_ids = {c.id for c in self.compartments}
        for ent in self.entities:
            if ent.id in seen:
                add("E101", "P0", f"duplicate entity id {ent.id}", ent.id)
            seen.add(ent.id)
            if ent.type not in ENTITY_TYPES:
                add("E102", "P0", f"invalid entity type '{ent.type}' for {ent.id}", ent.id)
            for ev in ent.evidence:
                if ev not in ev_ids:
                    add("E106", "P1", f"entity {ent.id} references unknown evidence {ev}", ent.id)
            if ent.compartment and ent.compartment not in comp_ids:
                add("E108", "P1", f"entity {ent.id} uses unknown compartment {ent.compartment}", ent.id)
            if ent.membrane_association and ent.membrane_association not in MEMBRANE_ASSOCIATIONS:
                add("E120", "P2",
                    f"entity {ent.id} has unknown membrane_association '{ent.membrane_association}'", ent.id)
            for member in ent.members or []:
                if member not in {e.id for e in self.entities}:
                    add("E119", "P1", f"complex {ent.id} lists unknown member {member}", ent.id)
            if ent.type == "complex" and ent.members and len(set(ent.members)) < 2:
                add("E121", "P2", f"complex {ent.id} lists fewer than two distinct members", ent.id)

        for it in self.interactions:
            if it.src not in seen or it.tgt not in seen:
                add("E103", "P0", f"interaction {it.id} has dangling endpoint ({it.src}->{it.tgt})", it.id)
            if it.type not in REL_TYPES:
                add("E104", "P0", f"invalid relation type '{it.type}' for {it.id}", it.id)
            for ev in it.evidence:
                if ev not in ev_ids:
                    add("E106", "P1", f"interaction {it.id} references unknown evidence {ev}", it.id)
            if not it.evidence:
                add("E105", "P0", f"interaction {it.id} has no evidence binding", it.id)
            if it.src == it.tgt and it.directed:
                add("E112", "P1", f"self-loop relation {it.id} declared directed", it.id)
            if it.negated and it.effect in ("positive", "negative"):
                add("E114", "P0",
                    f"relation {it.id} is negated in the source but carries polarity '{it.effect}'", it.id)
            if it.effect == "not_required" and it.negated:
                add("E114", "P0",
                    f"relation {it.id} is marked not_required and also negated; these are different claims", it.id)
            if it.modality == "not_required" and it.effect not in ("not_required", "unknown"):
                add("E114", "P0",
                    f"relation {it.id} has modality not_required but effect '{it.effect}'", it.id)
            if it.modality == "not_required" and it.type in POLAR_RELATIONS:
                add("E117", "P1",
                    f"relation {it.id} states 'not required' but is typed as regulatory '{it.type}'; "
                    f"prefer type 'requirement' to avoid an inhibitory reading", it.id)
            if it.modality not in MODALITIES:
                add("E115", "P1", f"relation {it.id} has unknown modality '{it.modality}'", it.id)
            if it.type in POLAR_RELATIONS and it.modality == "conditional" and not it.conditions:
                add("E116", "P2",
                    f"relation {it.id} is conditional but states no condition", it.id)

        for ev in self.evidence:
            if not ev.locator:
                add("E107", "P1", f"evidence {ev.id} lacks locator", ev.id)
            if ev.confidence not in CONFIDENCE:
                add("E111", "P2", f"evidence {ev.id} has unusual confidence '{ev.confidence}'", ev.id)
            if ev.reviewed and ev.reviewed not in ("agent_reviewed", "structure_only", "unresolved"):
                add("E118", "P2", f"evidence {ev.id} has unknown review state '{ev.reviewed}'", ev.id)

        # compartment hierarchy
        parents = {c.id: c.parent for c in self.compartments}
        for cid, parent in parents.items():
            if parent and parent not in parents:
                add("E108", "P1", f"compartment {cid} has unknown parent {parent}", cid)
        for cid in parents:
            chain, cur = set(), cid
            while cur and cur in parents:
                if cur in chain:
                    add("E108", "P0", f"compartment cycle at {cid}", cid)
                    break
                chain.add(cur)
                cur = parents[cur]

        for dm in self.data_mappings:
            if dm.entity and dm.entity not in seen:
                add("E109", "P0", f"data mapping {dm.id} targets unknown entity {dm.entity}", dm.id)
            if not dm.missing and dm.value is not None and not dm.unit:
                add("E110", "P1", f"data mapping {dm.id} has a value but no unit", dm.id)

        # same name, different type/species: must not be merged silently
        buckets: Dict[str, List[Entity]] = {}
        for ent in self.entities:
            buckets.setdefault(ent.name.strip().lower(), []).append(ent)
        for name, group in buckets.items():
            identity = {(g.type, g.species, g.state) for g in group}
            if len(group) > 1 and len(identity) > 1:
                add("E113", "P2",
                    f"name '{name}' used by {len(group)} entities with differing type/species/state; kept separate",
                    ",".join(g.id for g in group))
        return issues

    def contradictions(self) -> List[Dict[str, Any]]:
        """Pairs of relations stating opposite polarity for the same entity pair."""
        found: Dict[tuple, List[Interaction]] = {}
        for it in self.interactions:
            if it.type not in POLAR_RELATIONS or it.negated:
                continue
            key = tuple(sorted((it.src, it.tgt)))
            found.setdefault(key, []).append(it)
        out = []
        for key, group in found.items():
            effects = {g.effect for g in group}
            if "positive" in effects and "negative" in effects:
                out.append({"pair": list(key), "relations": [g.id for g in group]})
        return out

    def provenance_coverage(self) -> Dict[str, Any]:
        """Fraction of entities/interactions that carry resolvable evidence."""
        ev_ids = {e.id for e in self.evidence}
        ents = [e for e in self.entities]
        ints = [i for i in self.interactions]
        e_ok = sum(1 for e in ents if e.evidence and all(x in ev_ids for x in e.evidence))
        i_ok = sum(1 for i in ints if i.evidence and all(x in ev_ids for x in i.evidence))
        return {
            "entities": len(ents), "entities_with_evidence": e_ok,
            "interactions": len(ints), "interactions_with_evidence": i_ok,
            "entity_coverage": round(e_ok / len(ents), 4) if ents else 1.0,
            "interaction_coverage": round(i_ok / len(ints), 4) if ints else 1.0,
        }
