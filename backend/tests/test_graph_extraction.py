from app.services.entities import extract_entities, extract_mentions, extract_relations


def test_node_kinds_cover_every_supported_type():
    text = (
        "Cortex is a project written in Python. FastAPI and SQLAlchemy are libraries. "
        "`parse_document()` and class ResponseBuilder belong to it. "
        "The service exposes GET /api/v1/graph. INC-2041 mentions RAG, "
        "and Ada Lovelace approved it."
    )
    kinds = {(mention.name, mention.kind) for mention in extract_entities(text)}
    assert ("Python", "language") in kinds
    assert ("FastAPI", "technology") in kinds
    assert ("SQLAlchemy", "library") in kinds
    assert ("parse_document()", "function") in kinds
    assert ("ResponseBuilder", "class") in kinds
    assert ("GET /api/v1/graph", "api") in kinds
    assert ("INC-2041", "named_entity") in kinds
    assert ("Ada Lovelace", "named_entity") in kinds
    assert ("RAG", "research_concept") in kinds
    assert ("Cortex AI", "project") in kinds


def test_entities_are_deterministic_and_deduplicated():
    text = "FastAPI depends on Pydantic. FastAPI uses Pydantic models."
    first = [(m.name, m.kind) for m in extract_entities(text)]
    second = [(m.name, m.kind) for m in extract_entities(text)]
    assert first == second
    assert first.count(("FastAPI", "technology")) == 1
    assert len(extract_mentions(text)) > len(first)


def test_confirmed_relation_with_polarity():
    relations = extract_relations("FastAPI depends on Pydantic. Pydantic is required by FastAPI.")
    assert len(relations) == 1
    relation = relations[0]
    assert (relation.relation, relation.src.name, relation.dst.name) == (
        "depends_on",
        "FastAPI",
        "Pydantic",
    )
    assert relation.origin == "confirmed"
    assert relation.confidence == 0.88


def test_reversed_cue_flips_direction():
    relations = extract_relations("PostgreSQL is used by Cortex.")
    assert len(relations) == 1
    relation = relations[0]
    assert relation.relation == "uses_technology"
    assert relation.src.name == "Cortex AI"
    assert relation.dst.name == "PostgreSQL"


def test_contradiction_and_derived_relations():
    relations = {
        (r.relation, r.src.name, r.dst.name)
        for r in extract_relations("Cortex contradicts Jarvis OS. INC-2041 is derived from SEC-1.")
    }
    assert ("contradicts", "Cortex AI", "Jarvis OS") in relations
    assert ("derived_from", "INC-2041", "SEC-1") in relations


def test_inferred_edges_are_weak_and_adjacent_only():
    relations = extract_relations("Python, TypeScript and JavaScript are common.")
    inferred = [r for r in relations if r.origin == "inferred"]
    assert inferred
    assert all(r.relation == "related_to" for r in inferred)
    assert all(r.confidence <= 0.4 for r in inferred)
    # Only neighbouring mentions are linked, so a long list does not explode into
    # every possible pair.
    assert len(relations) <= 2


def test_evidence_quote_and_offsets_point_at_the_sentence():
    text = "Intro line.\nCortex uses FastAPI for the API layer.\nTrailing line."
    relations = extract_relations(text)
    edge = next(r for r in relations if r.relation == "uses_technology")
    assert edge.quote.startswith("Cortex uses FastAPI")
    assert text[edge.char_start : edge.char_end].strip() == edge.quote


def test_no_relation_without_a_cue_or_adjacency():
    assert extract_relations("FastAPI. Pydantic.") == []
    assert extract_relations("FastAPI") == []


def test_proper_nouns_do_not_duplicate_vocabulary_nodes():
    entities = extract_entities("Cortex AI uses FastAPI. Cortex AI is the product.")
    names = [entity.name for entity in entities]
    assert names.count("Cortex AI") == 1
