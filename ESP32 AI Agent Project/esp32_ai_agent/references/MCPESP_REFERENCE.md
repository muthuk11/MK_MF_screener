# mcpesp community reference

Source: https://github.com/ertgtct/mcpesp  
Reviewed commit: `9e1dabe483934f81959c99806be8a207727b7cc4`

This community Arduino ESP32 example exposes MCP-style JSON-RPC over HTTP with `initialize`, `tools/list`, and `tools/call`, using ArduinoJson 7, WebServer, and Wi-Fi.

Use it only as an architecture reference. At review time the repository declared no license, used plain HTTP, allowed `Access-Control-Allow-Origin: *`, and did not provide authentication or authorization. Do not copy substantial source without confirmed permission. Do not expose physical actuator tools on an untrusted network. Hardware-changing tools need authentication, authorization, bounded arguments, safe defaults, audit logging, a trusted network boundary, and explicit operator approval.

