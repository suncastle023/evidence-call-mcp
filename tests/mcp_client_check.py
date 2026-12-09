"""실제 MCP 클라이언트로 서버에 붙어 도구 목록과 호출을 확인한다 (빌더가 하는 일과 같은 경로).

실행: python -m tests.mcp_client_check http://localhost:8765/mcp
"""

import asyncio
import json
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def main(url: str) -> None:
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as s:
            init = await s.initialize()
            print("protocol", init.protocolVersion, "server", init.serverInfo.name)
            tools = (await s.list_tools()).tools
            for t in tools:
                print(f"- {t.name}: {len(t.description or '')}자 설명, 인자 {list((t.inputSchema or {}).get('properties', {}))}")
            r = await s.call_tool("check_utterance", {"kb_id": "welfare", "utterance": "아동수당은 만 8세 되면 끊겨요.",
                                                      "context": "여덟 살 되는데 계속 나와요?"})
            body = r.content[0].text
            print("check_utterance →", json.loads(body)["overall"], f"({len(body)}자)")
            r = await s.call_tool("answer_with_evidence", {"kb_id": "cafe", "question": "오늘 몇 시까지 해요?",
                                                           "keywords": "영업시간", "mode": "auto"})
            print("answer_with_evidence →", json.loads(r.content[0].text)["status"])


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8765/mcp"))
