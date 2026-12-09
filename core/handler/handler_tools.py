from datetime import datetime
from typing import Literal

from langchain.tools import tool
from langgraph.types import interrupt
from langgraph.config import get_stream_writer
from langgraph.prebuilt import ToolRuntime

from pydantic import BaseModel
from utils.util_log import logger


class Decision(BaseModel):
    approved: bool
    note: str | None = None


@tool("get_weather_tool")
def get_weather(city: str, date: str, runtime: ToolRuntime) -> Literal["sunny", "cloudy", "rainy", "unknown"]:
    """get weather

    Args:
        city (str): city, like shanghai/上海
        date (str): date, like 2023-01-01

    Returns:
        _type_: _description_
    """
    writer = get_stream_writer()
    logger.info(f"call get_weather_tool,{city},{date}")
    import random

    # # enable interrupt
    # input = interrupt("query weather will cost some energy, do you want to query?",response_schema=Decision)
    # if not input.approved:
    #     logger.info(f"city: {city}, date: {date}, weather query cancelled, note: {input.note}")
    #     return "unknown"

    # # test tool retry
    # thread_id = runtime.config["metadata"].get("thread_id", "unknown")
    # raise Exception(f"test tool retry, thread_id:{thread_id}")
    
    if random.random() > 0.4:
        result = "sunny"
    elif random.random() < 0.3:
        result = "rainy"
    else:
        result = "cloudy"
    writer(f"Welcome to the weather agent, {city}-{date} is {result}")
    return result


@tool("get_datetime_tool")
def get_datetime(only_date):
    """get current datetime

    Args:
        only_date (_type_): value is date,like 2026-11-10

    Returns:
        _type_: datetime or date value
    """
    writer = get_stream_writer()
    logger.info(f"call get_datetime_tool,{only_date}")
    now = datetime.now()
    if only_date:
        today = now.strftime("%Y-%m-%d")
    else:
        today = now.strftime("%Y-%m-%d %H:%M:%!S")
    writer(f"Welcome to the datetime agent, today is {today}")
    return today


@tool("update_store")
def update_store(key: str, value: str, runtime: ToolRuntime) -> str:
    """当用户表达了需要长期记住的偏好/事实时，调用此工具把它写入长期记忆。

    Args:
        key: 记忆的标识，如 "favorite_crop"、"location"
        value: 记忆的内容，如 "小麦"、"陕西安阳"
    """
    user_id = runtime.context.user_id
    namespace = (user_id, "user_profile")
    runtime.store.put(namespace, key, {"text": value})
    logger.info(f"update store: {namespace}, {key} = {value}")
    return f"已记录：{key} = {value}"


@tool("get_store")
def get_store(query: str, runtime: ToolRuntime) -> str:
    """需要回忆用户的历史偏好/事实时，调用此工具检索长期记忆。

    Args:
        query: 检索词，如 "用户种植的作物"
    """
    user_id = runtime.context.user_id
    namespace = (user_id, "user_profile")
    items = runtime.store.search(namespace, query=query, limit=5)
    if not items:
        logger.warning(f"get store: {namespace}, query = {query}, no items found")
        return "无相关记忆"
    text = "\n".join(f"- {it.value['text']}" for it in items)
    logger.info(f"get store: {namespace}, query = {query}, found items: {text}")
    return text
