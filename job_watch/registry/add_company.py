"""Adding a company to the registry from the terminal app, in steps the user follows one by one:

1. check (here): the typed name in the registry (names and aliases, no case or accents, close spelling).
   Found and no context given: already in the list (the user may add context if it is another company).
   Else: the next step.
2. identify (registry/identify.py): which company it is, from the name and the context: one web search
   and the public LLM chain (public data only, so cloud models are allowed; the local model when no
   Gemini model can answer). Asking to add a company is the agreement to spend its Serper request (one
   per try): no confirmation here, the use is said after; every other use of Serper asks first. The
   user confirms the company found (name, short description, source link), or adds context and tries
   again; nothing is added before.
3. careers page (registry/careers.py): its job list found and verified (its website first, then one web
   search), and the registry entry planned (the company, or its group when the group publishes its
   offers); written only after the user's OK to one final question; then a collection proposed.
"""
from typing import Literal

from pydantic import BaseModel

from job_watch.registry.lookup import RegistryMatch, find_company
from job_watch.registry.store import load_registry


class AddRequest(BaseModel):
    name: str
    context: str = ""                           # optional: what tells this company from another one


class CheckResult(BaseModel):
    request: AddRequest
    found: RegistryMatch | None
    next_step: Literal["already_listed", "identify"]


def check(request: AddRequest, registry: dict | None = None) -> CheckResult:
    """Step 1: is the company already in the registry? With a context, a company found under the same
    name may be another one: the next step identifies it."""
    found = find_company(request.name, load_registry() if registry is None else registry)
    listed = found is not None and not request.context.strip()
    return CheckResult(request=request, found=found, next_step="already_listed" if listed else "identify")
