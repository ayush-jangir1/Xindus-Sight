"""ADK invocation boundary shared by the web app, CLI, and evaluations."""
import asyncio
from functools import partial
from concurrent.futures import ThreadPoolExecutor

from google.adk import Workflow
from google.adk.agents import LlmAgent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import InMemoryRunner
from google.adk.workflow import node
from google.genai import types
from pydantic import PrivateAttr

from .agent import llm, prompts
from .models import AgentDrafts


# Blocking provider SDKs have separate capacity for interactive and proactive calls.
# A timed-out request can return its template without awaiting executor shutdown.
_CHAT_WRITERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="chat-writer")
_OPS_WRITERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ops-writer")


async def run_workflow(name, orchestrate, trigger):
    """One isolated ADK invocation. Business state lives outside its transient event stream."""
    root = node(name=name, rerun_on_resume=True)(orchestrate)
    workflow = Workflow(name="xindus", edges=[("START", root)])
    runner = InMemoryRunner(agent=workflow, app_name="wismo")
    try:
        session = await runner.session_service.create_session(app_name="wismo", user_id="local")
        content = types.Content(role="user", parts=[types.Part(text=trigger)])
        result = None
        async for event in runner.run_async(user_id="local", session_id=session.id, new_message=content):
            if event.output is not None:
                result = event.output
        if result is None:
            raise RuntimeError("The workflow ended without a result")
        return result
    finally:
        await runner.close()


class ShipmentModel(BaseLlm):
    """ADK model adapter for the existing Gemma and Claude transports."""
    _complete = PrivateAttr()
    _background: bool = PrivateAttr(default=False)

    async def generate_content_async(self, llm_request, stream=False):
        prompt = llm_request.contents[-1].parts[0].text
        pool = _OPS_WRITERS if self._background else _CHAT_WRITERS
        drafts, _ = await asyncio.get_running_loop().run_in_executor(pool, self._complete, prompt)
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=drafts.model_dump_json())]))


async def write_drafts(ctx, d, sheet, shp, message, sender, *, history=None, client=None,
                       only=None, budget=None, previous=None, feedback=None, background=False):
    if budget is not None and budget < 3:
        raise llm.LLMError("no time left for the LLM")
    transport = ShipmentModel(model=llm.model_name())
    transport._background = background
    complete = llm._gemma if llm.provider() == "gemma" and client is None else partial(llm._claude, client=client)
    transport._complete = partial(complete, history=llm._history(history), previous=previous,
                                  feedback=feedback, budget=budget)
    writer = LlmAgent(name="messaging_agent", model=transport, include_contents="none",
                      instruction=prompts.SYSTEM_PROMPT, output_schema=AgentDrafts)
    prompt = prompts.build_user_block(d, sheet, shp, message, sender, only=only)
    try:
        async with asyncio.timeout(budget):
            result = await ctx.run_node(writer, prompt, use_sub_branch=True)
        drafts = AgentDrafts.model_validate_json(result) if isinstance(result, str) else AgentDrafts.model_validate(result)
    except TimeoutError as err:
        raise llm.LLMError("Messaging agent exceeded the reply deadline") from err
    except Exception as err:
        # ADK can wrap a provider exception when a child node fails.
        raise llm.LLMError(str(err)) from err
    raw = drafts.model_dump_json()
    if client is not None or llm.provider() == "claude":
        raw = [{"type": "text", "text": raw}]
    return drafts, raw
