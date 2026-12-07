"""Use the scraper straight from Python, no server needed.

    python main.py

Each call validates its params with the same schema the API uses (so the
defaults apply) and returns the same JSON the API does, except that a list
keeps its `pagination` block instead of next / previous links. The results
are written to output/*.json.
"""
import json
import os

from dubizzle import api, schemas
from schema_fields import load_query

os.makedirs("output", exist_ok=True)


def run(schema_cls, impl, **params):
    data, error = load_query(schema_cls, {k: str(v) for k, v in params.items()})
    if error:
        raise ValueError(error)
    return impl(**data)


def save(name, data):
    path = os.path.join("output", name)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"saved {path}")


if __name__ == "__main__":
    # A penthouse in Downtown Dubai in full: price, size, permits, project, the agent's phone and email
    save("properties_details.json", run(schemas.PropertyDetailsSchema, api.properties_details, id='17032779'))

    # The first 50 homes for rent, in Dubizzle's own order: price, beds, size, area, photos and agent
    save("properties_search.json", run(schemas.PropertiesSearchSchema, api.properties_search))

    # The first 50 new off-plan projects: starting price, handover, completion and developer
    save("projects_search.json", run(schemas.ProjectsSearchSchema, api.projects_search))
