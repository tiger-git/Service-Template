import sqlite3
from typing import Any, Dict, Generic, Iterator, List
import uuid

from pydantic import BaseModel
from langchain_openai import ChatOpenAI
from langchain.agents import create_agent
from langchain_core.prompts import ChatPromptTemplate, HumanMessagePromptTemplate
from langchain_core.messages import BaseMessage
from langchain.agents.middleware import SummarizationMiddleware, ToolRetryMiddleware
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import StateSnapshot, Command
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.serde.encrypted import EncryptedSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.store.base import BaseStore
from langgraph.store.postgres import PostgresStore

from utils.util_log import logger
from core.handler.handler_tools import (
    get_weather,
    get_datetime,
    Decision,
    update_store,
    get_store,
)
from core.init_config import configure
from core.services.service_models import ModelService, T
from core.services.service_postgres import postgres_pool
from core.items.item_llm_response import LLMResponse, WeatherAgentResponse
from core.items.item_state import DemoContext

# from core.services.service_milvus import milvus_handler


class AgentResponse(BaseModel, Generic[T]):
    structured_response: T | None
    messages: List[BaseMessage]


class AgentService(ModelService[T]):
    def __init__(
        self, model, output_model, tools: List = [], enable_encryption: bool = False
    ):
        super().__init__(model, output_model)
        self._checkpoint: BaseCheckpointSaver = None
        self._store: BaseStore = None
        self._serde: EncryptedSerializer = None
        self.enable_encryption = enable_encryption
        self._agent = None
        self.tools = tools

    @property
    def agent(self) -> CompiledStateGraph:
        if self._agent is None:
            self._agent = self._build_agent()
        return self._agent

    def _build_agent(self):
        agent = create_agent(
            model=self.llm,
            tools=self.tools,
            system_prompt=self._system_prompt,
            response_format=self.output_model,
            checkpointer=self.checkpoint,  # checkpoint from SqliteSaver/PostgresSaver
            store=self.store,  # store from PostgresStore
            name="AgentService",
            middleware=[
                SummarizationMiddleware(
                    model=self.llm,
                    keep=["messages", 2],
                    max_tokens_before_summary=500,   # 故意调小
                )
            ]
        )
        return agent

    @property
    def serde(self):
        if not self.enable_encryption:
            return None
        if self._serde is None:
            self._serde = EncryptedSerializer.from_pycryptodome_aes()
        return self._serde

    @property
    def checkpoint(self):
        if self._checkpoint is None:
            # # SqliteSaver
            # conn = sqlite3.connect("checkpoints.sqlite", check_same_thread=False)
            # checkpointer = SqliteSaver(conn, serde=self.serde)
            # checkpointer.setup()

            # PostgresSaver
            checkpointer = PostgresSaver(postgres_pool, serde=self.serde)
            checkpointer.setup()
            self._checkpoint = checkpointer
        return self._checkpoint

    @property
    def store(self):
        if self._store is None:
            # PostgresStore
            self._store = PostgresStore(postgres_pool)
            self._store.setup()
        return self._store

    @property
    def llm(self):
        if self._model not in self._instince:
            self._instince[self._model] = ChatOpenAI(
                model=self._model,
                base_url=configure.bailian_api_base,
                api_key=configure.bailian_api_key,
            )
        return self._instince[self._model]

    def export_graph_mermaid(self,file:str,file_dir="static"):
        """export agent graph mermaid

        Args:
            file (str): _description_
            file_dir (str, optional): _description_. Defaults to "static".
        """
        graph = self.agent.get_graph()
        content = graph.draw_mermaid_png()
        with open(f"{file_dir}/{file}", "wb") as f:
            f.write(content)
        logger.info(f"Graph mermaid exported to {file}")
        return
    
    def get_messages(self, params: Dict[str, str], content: str = None):
        if content:
            return HumanMessagePromptTemplate.from_template(content).format_messages(
                **params
            )
        return self._human_prompt.format_messages(**params)

    def get_format_agent_response(self, result) -> AgentResponse[T]:
        result = AgentResponse.model_validate(result)
        return result

    def get_state(
        self, thread_id: str, checkpoint_id: str = None, is_history=False
    ) -> StateSnapshot | Iterator[StateSnapshot]:
        """
        Get the state of the agent for a given thread ID.

        Args:
            thread_id (str): The ID of the thread for which to get the state.
            checkpoint_id (str, optional): The ID of the checkpoint to retrieve. Defaults to None.
            is_history (bool, optional): Whether to retrieve the history of the thread. Defaults to False.

        Returns:
            StateSnapshot|Iterator[StateSnapshot]: The state of the agent for the given thread ID.
        """
        config = {"configurable": {"thread_id": thread_id}}
        if is_history:
            history_state = self.agent.get_state_history(config)
            return history_state
        if checkpoint_id:
            config["configurable"]["checkpoint_id"] = checkpoint_id
        current_state = self.agent.get_state(config)
        return current_state

    def generate_thread_id(self):
        return str(uuid.uuid4())


class ToolAgentService(AgentService[WeatherAgentResponse]):
    def __init__(self, model):
        super().__init__(model, WeatherAgentResponse, [get_weather, get_datetime])

    def test_stream(self, input_info, config_info):
        """自定义stream 消息

        Args:
            input_info (_type_): _description_
            config_info (_type_): _description_
        """
        stream = self.agent.stream(
            input_info,
            config=config_info,
            stream_mode=["updates", "custom"],
            version="v2",
        )
        for chunk in stream:
            if chunk["type"] == "custom":
                print(f"custom message:{chunk['data']}")
            elif chunk["type"] == "updates":
                pass
        return

    def test_stream_events(self, input_info, config_info):
        """event stream

        Args:
            input_info (_type_): _description_
            config_info (_type_): _description_

        Returns:
            _type_: _description_
        """
        stream = self.agent.stream_events(input_info, config=config_info, version="v3")
        for message in stream.messages:
            for delta in message.text:
                print(delta, end="", flush=True)
            for chunk in message.tool_calls:
                print(f"tool call chunk: {chunk}")
            finalized = message.tool_calls.get()
            if finalized:
                print(f"finalized tool calls: {finalized}")

        for call in stream.tool_calls:
            print(f"{call.tool_name}({call.input})")
            for delta in call.output_deltas:
                print(delta, end="", flush=True)
            print(call.output, call.error)
        final = stream.output
        return final

    def test_command(self, input_info, config_info):
        """command confirm
            - 依赖 checkpoint，存储进度

        Args:
            input_info (_type_): _description_
            config_info (_type_): _description_

        Returns:
            _type_: _description_
        """
        try:
            result = self.agent.invoke(input_info, config=config_info)
            pending = result["__interrupt__"][0]
            assert pending.response_schema == Decision.model_json_schema()
            result = self.agent.invoke(
                Command(resume={"approved": True}), config=config_info
            )  # 实际场景等待二次唤醒
            return result
        except Exception as e:
            logger.error(f"Error in test_command: {e}")

    def test_checkpoint(self):
        """多轮对话记忆

        Args:
            input_info (_type_): _description_
            config_info (_type_): _description_

        Returns:
            _type_: _description_
        """
        thread_id = self.generate_thread_id()
        config_info = {"configurable": {"thread_id": thread_id}}
        messages = self.get_messages({"question": "西安今天天气如何"})
        input_info = {"messages": messages}
        result = self.test_command(input_info, config_info)

        # checkpoint 短期记忆
        input_info["messages"] = self.get_messages({"question": "明天呢"})
        result = self.test_command(input_info, config_info)
        return result


class RAGAgentService(AgentService[LLMResponse]):
    def __init__(self, model):
        super().__init__(model, LLMResponse, [])

    def _build_agent(self):
        agent = create_agent(
            model=self.llm,
            tools=[get_weather, get_datetime, update_store, get_store],
            system_prompt=self._system_prompt,
            response_format=self.output_model,
            checkpointer=self.checkpoint,  # checkpoint from SqliteSaver/PostgresSaver
            store=self.store,  # store from PostgresStore
            # state_schema=DemoAgentState,
            context_schema=DemoContext,
            middleware=[ToolRetryMiddleware(max_retries=2)],
        )
        return agent

    def test_store(self):
        """跨会话记忆

        Returns:
            _type_: _description_
        """
        context = DemoContext(user_id="farmer_zhang")
        thread_id = self.generate_thread_id()
        config_info = {"configurable": {"thread_id": thread_id}}
        # messages = self.get_messages(
        #     {"question": "请记住，我长期生活在西安，今天天气如何"}
        # )
        messages = self.get_messages({"question": "今天天气如何"})
        input_info = {"messages": messages}
        result = self.agent.invoke(input_info, config=config_info, context=context)
        return result


if __name__ == "__main__":
    service = ToolAgentService(configure.bailian_model)
    # service.export_graph_mermaid("agent_graph.png")
    
    thread_id = "edeccba9-d5a6-4a43-b7ab-c4d9b9e5d9c0"
    # thread_id = service.generate_thread_id()

    config_info = {"configurable": {"thread_id": thread_id}}

    # messages = service.get_messages({"question": "hello?"})
    messages = service.get_messages({"question": "西安今天天气如何"})

    input_info = {"messages":messages}
    service.test_stream_events(input_info,config_info)

    # RAG
    rag_service = RAGAgentService(configure.bailian_model)
    # rag_service.test_store()

    # result = prompt_service.run_demo_rag_agent("最近要去北京出差，至少待3天，帮我规划下行程，并请帮我提供报销标准。注意出行当天往返地必须是晴天，接受顺延日期。")
    pass
