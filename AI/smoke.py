import asyncio
from AI import Brain, SerialClient, ClientSession, StdioServerParameters, ROOT, stdio_client, sys


async def check():
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "MCP.py")])
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            try:
                await SerialClient(session).send({"device": "power"})
            except ConnectionError as exc:
                assert "Unknown device" in str(exc), exc
                print("MCP guard OK")
            else:
                raise AssertionError("Power was accepted")
    brain = Brain()
    plan = await brain.decide(dict(event="user", text="Засвітися зеленим", muted=False))
    assert plan.rgb == [0, 255, 0], plan
    print("Ollama + RGB OK")


if __name__ == "__main__":
    asyncio.run(check())
