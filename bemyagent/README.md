# Be My Agent 빌더 준비물

- `system_prompt.md`: 빌더 에이전트 시스템 프롬프트 초안. 숫자·판정은 도구 결과만 쓰고, 도구 text 를 그대로 옮긴다.
- `scenarios.json`: 심사 시나리오(T0~T16). 발화, 불러야 할 도구와 인자, 확인할 결과.
- `run_scenarios.py`: 시나리오의 도구 호출을 MCP 서버에 직접 보내 기대값과 비교하고, 반복 호출 결과가 같은지 본다.
- `expected_outputs.md`: 위 스크립트가 만든 시나리오별 도구 text 전문.

```bash
python -m mcp_server.server &                                   # 로컬 서버
python bemyagent/run_scenarios.py http://localhost:8000/mcp --repeat 5
python bemyagent/run_scenarios.py https://<배포 주소>/mcp           # 배포 후 같은 확인
```
