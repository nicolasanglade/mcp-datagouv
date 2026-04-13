#!/usr/bin/env python3
"""
MCP Server pour l'API data.gouv.fr
Expose les données publiques françaises via le Model Context Protocol.
"""

import csv
import io
import json
from typing import Any

import httpx
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import (
    TextContent,
    Tool,
)

# Base URL de l'API data.gouv.fr
DATAGOUV_API = "https://www.data.gouv.fr/api/1"

app = Server("datagouv-mcp")

# Client HTTP partagé avec un timeout raisonnable
http_client = httpx.Client(
    timeout=30.0,
    headers={
        "User-Agent": "mcp-datagouv/1.0 (MCP Server for data.gouv.fr)",
        "Accept": "application/json",
    },
)


def _format_dataset(ds: dict) -> str:
    """Formate un dataset en texte lisible."""
    lines = [
        f"ID: {ds.get('id', 'N/A')}",
        f"Titre: {ds.get('title', 'N/A')}",
        f"Slug: {ds.get('slug', 'N/A')}",
        f"Description: {(ds.get('description') or '')[:300]}{'...' if len(ds.get('description') or '') > 300 else ''}",
        f"Organisation: {(ds.get('organization') or {}).get('name', ds.get('owner', {}).get('fullname', 'N/A') if ds.get('owner') else 'N/A')}",
        f"Créé le: {ds.get('created_at', 'N/A')}",
        f"Mis à jour: {ds.get('last_modified', 'N/A')}",
        f"Nombre de ressources: {ds.get('resources', []) and len(ds.get('resources', []))}",
        f"URL: https://www.data.gouv.fr/fr/datasets/{ds.get('slug', ds.get('id', ''))}",
    ]
    tags = ds.get("tags", [])
    if tags:
        lines.append(f"Tags: {', '.join(tags[:10])}")
    return "\n".join(lines)


def _format_resource(res: dict) -> str:
    """Formate une ressource en texte lisible."""
    lines = [
        f"ID: {res.get('id', 'N/A')}",
        f"Titre: {res.get('title', 'N/A')}",
        f"Type: {res.get('type', 'N/A')}",
        f"Format: {res.get('format', 'N/A')}",
        f"URL: {res.get('url', 'N/A')}",
        f"Taille: {res.get('filesize', 'N/A')} octets" if res.get('filesize') else "Taille: N/A",
        f"Mime-type: {res.get('mime', 'N/A')}",
        f"Créé le: {res.get('created_at', 'N/A')}",
        f"Mis à jour: {res.get('last_modified', 'N/A')}",
        f"Description: {(res.get('description') or '')[:200]}",
    ]
    return "\n".join(lines)


@app.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="search_datasets",
            description=(
                "Recherche des jeux de données (datasets) sur data.gouv.fr. "
                "Retourne une liste de datasets correspondant à la requête avec leurs métadonnées."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Termes de recherche (ex: 'population commune', 'accidents routiers')",
                    },
                    "page": {
                        "type": "integer",
                        "description": "Numéro de page (commence à 1)",
                        "default": 1,
                        "minimum": 1,
                    },
                    "page_size": {
                        "type": "integer",
                        "description": "Nombre de résultats par page (max 100)",
                        "default": 10,
                        "minimum": 1,
                        "maximum": 100,
                    },
                    "organization": {
                        "type": "string",
                        "description": "Filtrer par ID ou slug d'organisation (optionnel)",
                    },
                    "tag": {
                        "type": "string",
                        "description": "Filtrer par tag (optionnel)",
                    },
                    "sort": {
                        "type": "string",
                        "description": "Tri des résultats: 'created', '-created', 'last_modified', '-last_modified', 'followers', '-followers', 'views', '-views'",
                        "default": "-last_modified",
                    },
                },
                "required": ["query"],
            },
        ),
        Tool(
            name="get_dataset",
            description=(
                "Récupère les détails complets d'un dataset data.gouv.fr par son ID ou son slug. "
                "Retourne les métadonnées et la liste des ressources disponibles."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "dataset_id": {
                        "type": "string",
                        "description": "ID ou slug du dataset (ex: '5906674c88ee386cdb80e7e9' ou 'accidents-corporels-de-la-circulation')",
                    },
                },
                "required": ["dataset_id"],
            },
        ),
        Tool(
            name="list_dataset_resources",
            description=(
                "Liste toutes les ressources (fichiers) disponibles dans un dataset data.gouv.fr. "
                "Retourne les URLs, formats et métadonnées de chaque fichier."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "dataset_id": {
                        "type": "string",
                        "description": "ID ou slug du dataset",
                    },
                    "format_filter": {
                        "type": "string",
                        "description": "Filtrer par format de fichier (ex: 'csv', 'json', 'xlsx') - optionnel",
                    },
                },
                "required": ["dataset_id"],
            },
        ),
        Tool(
            name="get_resource_info",
            description=(
                "Récupère les informations détaillées d'une ressource spécifique d'un dataset data.gouv.fr."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "dataset_id": {
                        "type": "string",
                        "description": "ID ou slug du dataset",
                    },
                    "resource_id": {
                        "type": "string",
                        "description": "ID de la ressource",
                    },
                },
                "required": ["dataset_id", "resource_id"],
            },
        ),
        Tool(
            name="download_csv",
            description=(
                "Télécharge et retourne le contenu d'un fichier CSV depuis data.gouv.fr. "
                "Retourne un aperçu des premières lignes avec les en-têtes de colonnes et les statistiques."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "URL directe du fichier CSV à télécharger",
                    },
                    "max_rows": {
                        "type": "integer",
                        "description": "Nombre maximum de lignes à retourner (défaut: 50, max: 500)",
                        "default": 50,
                        "minimum": 1,
                        "maximum": 500,
                    },
                    "delimiter": {
                        "type": "string",
                        "description": "Délimiteur CSV (défaut: auto-détection, sinon ',' ou ';')",
                        "default": "",
                    },
                    "encoding": {
                        "type": "string",
                        "description": "Encodage du fichier (défaut: utf-8, essaie aussi latin-1)",
                        "default": "utf-8",
                    },
                },
                "required": ["url"],
            },
        ),
        Tool(
            name="search_organizations",
            description=(
                "Recherche des organisations productrices de données sur data.gouv.fr "
                "(ministères, collectivités, agences publiques, etc.)."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Nom ou termes de recherche de l'organisation",
                    },
                    "page_size": {
                        "type": "integer",
                        "description": "Nombre de résultats (max 100)",
                        "default": 10,
                        "minimum": 1,
                        "maximum": 100,
                    },
                },
                "required": ["query"],
            },
        ),
        Tool(
            name="get_dataset_discussions",
            description=(
                "Récupère les discussions et commentaires d'un dataset data.gouv.fr. "
                "Utile pour comprendre les problèmes connus ou les précisions sur les données."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "dataset_id": {
                        "type": "string",
                        "description": "ID ou slug du dataset",
                    },
                },
                "required": ["dataset_id"],
            },
        ),
    ]


@app.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
    try:
        if name == "search_datasets":
            return await _search_datasets(arguments)
        elif name == "get_dataset":
            return await _get_dataset(arguments)
        elif name == "list_dataset_resources":
            return await _list_dataset_resources(arguments)
        elif name == "get_resource_info":
            return await _get_resource_info(arguments)
        elif name == "download_csv":
            return await _download_csv(arguments)
        elif name == "search_organizations":
            return await _search_organizations(arguments)
        elif name == "get_dataset_discussions":
            return await _get_dataset_discussions(arguments)
        else:
            return [TextContent(type="text", text=f"Outil inconnu: {name}")]
    except httpx.HTTPStatusError as e:
        return [TextContent(type="text", text=f"Erreur API data.gouv.fr ({e.response.status_code}): {e.response.text[:500]}")]
    except httpx.RequestError as e:
        return [TextContent(type="text", text=f"Erreur réseau: {str(e)}")]
    except Exception as e:
        return [TextContent(type="text", text=f"Erreur inattendue: {str(e)}")]


async def _search_datasets(args: dict) -> list[TextContent]:
    params: dict[str, Any] = {
        "q": args["query"],
        "page": args.get("page", 1),
        "page_size": args.get("page_size", 10),
        "sort": args.get("sort", "-last_modified"),
    }
    if args.get("organization"):
        params["organization"] = args["organization"]
    if args.get("tag"):
        params["tag"] = args["tag"]

    resp = http_client.get(f"{DATAGOUV_API}/datasets/", params=params)
    resp.raise_for_status()
    data = resp.json()

    total = data.get("total", 0)
    page = data.get("page", 1)
    page_size = data.get("page_size", 10)
    datasets = data.get("data", [])

    if not datasets:
        return [TextContent(type="text", text=f"Aucun dataset trouvé pour la recherche: '{args['query']}'")]

    lines = [
        f"Résultats pour '{args['query']}': {total} dataset(s) trouvé(s) (page {page}, {len(datasets)} affichés)",
        "=" * 60,
    ]
    for i, ds in enumerate(datasets, 1):
        lines.append(f"\n[{i}] {_format_dataset(ds)}")
        lines.append("-" * 40)

    return [TextContent(type="text", text="\n".join(lines))]


async def _get_dataset(args: dict) -> list[TextContent]:
    dataset_id = args["dataset_id"]
    resp = http_client.get(f"{DATAGOUV_API}/datasets/{dataset_id}/")
    resp.raise_for_status()
    ds = resp.json()

    resources = ds.get("resources", [])
    lines = [
        "DATASET DATA.GOUV.FR",
        "=" * 60,
        _format_dataset(ds),
        "",
        f"RESSOURCES ({len(resources)} fichier(s)):",
        "-" * 40,
    ]
    for i, res in enumerate(resources[:20], 1):
        lines.append(
            f"[{i}] {res.get('title', 'N/A')} "
            f"| Format: {res.get('format', 'N/A')} "
            f"| ID: {res.get('id', 'N/A')}"
        )
        lines.append(f"    URL: {res.get('url', 'N/A')}")

    if len(resources) > 20:
        lines.append(f"... et {len(resources) - 20} autres ressources")

    return [TextContent(type="text", text="\n".join(lines))]


async def _list_dataset_resources(args: dict) -> list[TextContent]:
    dataset_id = args["dataset_id"]
    format_filter = args.get("format_filter", "").lower()

    resp = http_client.get(f"{DATAGOUV_API}/datasets/{dataset_id}/")
    resp.raise_for_status()
    ds = resp.json()

    resources = ds.get("resources", [])
    if format_filter:
        resources = [
            r for r in resources
            if (r.get("format") or "").lower() == format_filter
            or format_filter in (r.get("url") or "").lower()
        ]

    if not resources:
        msg = f"Aucune ressource trouvée dans le dataset '{dataset_id}'"
        if format_filter:
            msg += f" avec le format '{format_filter}'"
        return [TextContent(type="text", text=msg)]

    lines = [
        f"Ressources du dataset: {ds.get('title', dataset_id)}",
        f"Total: {len(resources)} ressource(s)" + (f" (filtrées par format: {format_filter})" if format_filter else ""),
        "=" * 60,
    ]
    for i, res in enumerate(resources, 1):
        lines.append(f"\n[{i}] {_format_resource(res)}")
        lines.append("-" * 40)

    return [TextContent(type="text", text="\n".join(lines))]


async def _get_resource_info(args: dict) -> list[TextContent]:
    dataset_id = args["dataset_id"]
    resource_id = args["resource_id"]

    resp = http_client.get(f"{DATAGOUV_API}/datasets/{dataset_id}/resources/{resource_id}/")
    resp.raise_for_status()
    res = resp.json()

    lines = [
        "RESSOURCE DATA.GOUV.FR",
        "=" * 60,
        _format_resource(res),
    ]
    # Schéma de données si disponible
    schema = res.get("schema")
    if schema:
        lines.append(f"\nSchéma: {json.dumps(schema, ensure_ascii=False, indent=2)[:500]}")

    return [TextContent(type="text", text="\n".join(lines))]


async def _download_csv(args: dict) -> list[TextContent]:
    url = args["url"]
    max_rows = min(args.get("max_rows", 50), 500)
    delimiter = args.get("delimiter", "")
    encoding = args.get("encoding", "utf-8")

    # Téléchargement du fichier
    resp = http_client.get(url, follow_redirects=True)
    resp.raise_for_status()

    # Détection de l'encodage si nécessaire
    content = None
    for enc in [encoding, "utf-8", "latin-1", "cp1252", "iso-8859-1"]:
        try:
            content = resp.content.decode(enc)
            encoding = enc
            break
        except UnicodeDecodeError:
            continue

    if content is None:
        return [TextContent(type="text", text="Impossible de décoder le fichier avec les encodages supportés.")]

    # Auto-détection du délimiteur
    if not delimiter:
        sample = content[:2000]
        counts = {d: sample.count(d) for d in [",", ";", "\t", "|"]}
        delimiter = max(counts, key=counts.get)

    # Parsing CSV
    reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)
    try:
        headers = reader.fieldnames or []
        rows = []
        total_rows = 0
        for row in reader:
            total_rows += 1
            if total_rows <= max_rows:
                rows.append(row)
    except csv.Error as e:
        return [TextContent(type="text", text=f"Erreur de parsing CSV: {str(e)}")]

    if not headers:
        return [TextContent(type="text", text="Le fichier CSV ne contient pas d'en-têtes détectables.")]

    lines = [
        f"FICHIER CSV: {url.split('/')[-1]}",
        f"Encodage: {encoding} | Délimiteur: {repr(delimiter)}",
        f"Colonnes ({len(headers)}): {', '.join(headers)}",
        f"Lignes affichées: {len(rows)} / {total_rows} total",
        "=" * 60,
    ]

    # Affichage des données en tableau
    col_widths = {h: min(max(len(h), max((len(str(r.get(h, ""))) for r in rows), default=0)), 25) for h in headers}
    header_line = " | ".join(h[:col_widths[h]].ljust(col_widths[h]) for h in headers)
    lines.append(header_line)
    lines.append("-" * min(len(header_line), 120))

    for row in rows:
        row_line = " | ".join(str(row.get(h, ""))[:col_widths[h]].ljust(col_widths[h]) for h in headers)
        lines.append(row_line[:200])  # Limiter la largeur de ligne

    if total_rows > max_rows:
        lines.append(f"\n... {total_rows - max_rows} ligne(s) supplémentaire(s) non affichée(s)")
        lines.append(f"Augmentez max_rows pour voir plus de données.")

    return [TextContent(type="text", text="\n".join(lines))]


async def _search_organizations(args: dict) -> list[TextContent]:
    params = {
        "q": args["query"],
        "page_size": args.get("page_size", 10),
    }
    resp = http_client.get(f"{DATAGOUV_API}/organizations/", params=params)
    resp.raise_for_status()
    data = resp.json()

    orgs = data.get("data", [])
    total = data.get("total", 0)

    if not orgs:
        return [TextContent(type="text", text=f"Aucune organisation trouvée pour: '{args['query']}'")]

    lines = [
        f"Organisations correspondant à '{args['query']}': {total} trouvée(s)",
        "=" * 60,
    ]
    for i, org in enumerate(orgs, 1):
        lines.append(f"\n[{i}] {org.get('name', 'N/A')}")
        lines.append(f"    ID: {org.get('id', 'N/A')}")
        lines.append(f"    Slug: {org.get('slug', 'N/A')}")
        lines.append(f"    Datasets: {org.get('metrics', {}).get('datasets', 'N/A')}")
        lines.append(f"    Description: {(org.get('description') or '')[:150]}")
        lines.append(f"    URL: https://www.data.gouv.fr/fr/organizations/{org.get('slug', '')}")
        lines.append("-" * 40)

    return [TextContent(type="text", text="\n".join(lines))]


async def _get_dataset_discussions(args: dict) -> list[TextContent]:
    dataset_id = args["dataset_id"]
    params = {"for": dataset_id, "page_size": 20}

    resp = http_client.get(f"{DATAGOUV_API}/discussions/", params=params)
    resp.raise_for_status()
    data = resp.json()

    discussions = data.get("data", [])
    total = data.get("total", 0)

    if not discussions:
        return [TextContent(type="text", text=f"Aucune discussion trouvée pour le dataset '{dataset_id}'.")]

    lines = [
        f"Discussions du dataset '{dataset_id}': {total} discussion(s)",
        "=" * 60,
    ]
    for i, disc in enumerate(discussions, 1):
        lines.append(f"\n[{i}] Sujet: {disc.get('title', 'N/A')}")
        lines.append(f"    Créé le: {disc.get('created', 'N/A')}")
        lines.append(f"    Clos: {'Oui' if disc.get('closed') else 'Non'}")
        for j, msg in enumerate(disc.get("discussion", [])[:3], 1):
            posted = msg.get("posted_on", "N/A")
            user = (msg.get("posted_by") or {}).get("fullname", "Anonyme")
            body = (msg.get("content") or "")[:200]
            lines.append(f"    Msg {j} ({posted}, {user}): {body}")
        lines.append("-" * 40)

    return [TextContent(type="text", text="\n".join(lines))]


async def main():
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
