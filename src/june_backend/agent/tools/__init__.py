from june_backend.agent.tools.calculator import add, divide, multiply, subtract

tools = [add, subtract, multiply, divide]
tools_by_name = {item.name: item for item in tools}
