"""AI provider layer (Phase 3).

* ``base``      - provider interface, request/result types, errors.
* ``cost``      - global cost control. External spend defaults to zero.
* ``manual``    - Manual Claude-assisted mode: the app writes a prompt, the
                  owner pastes it into Claude and pastes the answer back.
                  No Claude API access is used or needed.
* ``ollama``    - optional local Ollama server (loopback / private network only).
* ``external``  - placeholder for future paid API providers. Disabled; it can
                  never make a request.
* ``registry``  - picks a provider by name and applies the cost guard.
"""
