"""IA del editor de contenidos.

El editor manda la petición del profe, el curso y lo que tiene seleccionado.
El LLM devuelve una PROPUESTA: { mensaje, ops }, con las mismas operaciones
que usa el profe en la interfaz. Aquí no se aplica nada: el editor valida
las ops, se las enseña al profe y él decide.

La clave de OpenAI solo vive aquí (en .env), nunca en el navegador.
"""

import json
from typing import Any

from fastapi import APIRouter, HTTPException
from openai import APIError, AsyncOpenAI
from pydantic import BaseModel

from app.config import get_settings

router = APIRouter(prefix="/api/ia", tags=["ia"])

# Reglas que añade el servidor al contrato que manda el editor.
REGLAS_SERVIDOR = """
Reglas del servidor:
- Para parsons, traza, bug y teoría usa SIEMPRE la forma A (plantilla + parametros).
  Es lo más fiable: el editor genera el código y la corrección.
- Solo si usas la forma B (HTML libre):
  - Ya hay un CSS base. Variables: --acento, --ok, --mal, --pista, --texto, --suave, --borde, --caja.
    Clases listas: .acciones, button.sec, .feedback con .ok / .mal / .pista. El "css" es solo lo propio.
  - Botón #comprobar que llama a Plataforma.enviar(respuesta), botón #pista que llama a
    Plataforma.pista() y un <p id="feedback" class="feedback">. Di solo si es correcto; nunca la solución.
  - "solucion" es exactamente el valor JSON que el JS envía cuando la respuesta es correcta.
  - Si el alumno escribe texto, que sea corto (un valor, una salida), nunca código.
- El código de ejemplo para el alumno, en Python salvo que el profe pida otro lenguaje.
- Escribe en español.
- En tema.add incluye un "id" nuevo (p. ej. "tema_x1") y mete sus artifacts dentro de "tema.artifacts".
- Para modificar algo existente usa sus "id" tal como aparecen en el curso.
"""


class PeticionPropuesta(BaseModel):
    prompt: str
    curso: dict[str, Any]
    seleccion: dict[str, Any] | None = None
    contrato: str


class Propuesta(BaseModel):
    mensaje: str
    ops: list[dict[str, Any]]


def curso_para_el_modelo(curso: dict[str, Any], seleccion: dict[str, Any] | None) -> dict[str, Any]:
    """Recorta el curso para no gastar tokens: el código completo solo
    del artifact seleccionado; del resto, sus datos básicos."""
    sel = (seleccion or {}).get("artifactId")
    temas = []
    for tema in curso.get("temas", []):
        artifacts = []
        for a in tema.get("artifacts", []):
            if a.get("id") == sel:
                # Si salió de una plantilla, sus parametros bastan: el HTML se regenera.
                if a.get("parametros"):
                    a = {k: v for k, v in a.items() if k not in ("html", "css", "js")}
                artifacts.append(a)
            else:
                artifacts.append({k: a.get(k) for k in ("id", "tipo", "plantilla", "titulo", "concepto")})
        temas.append({**tema, "artifacts": artifacts})
    return {**curso, "temas": temas}


@router.post("/propuesta")
async def propuesta(p: PeticionPropuesta) -> Propuesta:
    ajustes = get_settings()
    if not ajustes.openai_api_key:
        raise HTTPException(503, "Falta OPENAI_API_KEY en el .env del backend")

    contexto = {
        "peticion_del_profesor": p.prompt,
        "seleccion": p.seleccion,
        "curso": curso_para_el_modelo(p.curso, p.seleccion),
    }
    cliente = AsyncOpenAI(api_key=ajustes.openai_api_key)
    try:
        respuesta = await cliente.chat.completions.create(
            model=ajustes.openai_model,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": p.contrato + "\n" + REGLAS_SERVIDOR},
                {"role": "user", "content": json.dumps(contexto, ensure_ascii=False)},
            ],
        )
    except APIError as e:
        raise HTTPException(502, f"OpenAI: {e.message}") from e

    texto = respuesta.choices[0].message.content or "{}"
    try:
        datos = json.loads(texto)
        return Propuesta(mensaje=str(datos.get("mensaje", "")), ops=list(datos.get("ops", [])))
    except (json.JSONDecodeError, TypeError, ValueError) as e:
        raise HTTPException(502, f"El modelo no devolvió JSON válido: {texto[:300]}") from e
