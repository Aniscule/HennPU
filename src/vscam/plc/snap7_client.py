from __future__ import annotations

"""Utilitários de conexão e leitura Snap7.

Este módulo centraliza operações simples de I/O no PLC e oferece dois modos
seguros de uso:

1. **Conexão temporária**: abre, lê e fecha dentro da mesma chamada.
2. **Conexão compartilhada**: reutiliza um ``snap7.client.Client`` já
   conectado, evitando multiplicar sessões no PLC.
"""

from dataclasses import dataclass
from typing import Final

import snap7

DEFAULT_CHUNK_SIZE: Final[int] = 200


@dataclass(frozen=True)
class PlcConn:
    """Parâmetros de conexão TCP/IP com o PLC.

    Attributes:
        ip: Endereço IP do PLC.
        rack: Rack da CPU.
        slot: Slot da CPU.
        port: Porta TCP do protocolo S7.
    """

    ip: str
    rack: int = 0
    slot: int = 1
    port: int = 102


def connect_plc(conn: PlcConn) -> snap7.client.Client:
    """Cria e conecta um novo client Snap7.

    Args:
        conn: Parâmetros de conexão com o PLC.

    Returns:
        Client Snap7 já conectado.
    """

    client = snap7.client.Client()
    client.connect(conn.ip, conn.rack, conn.slot, conn.port)
    return client


def disconnect_plc(client: snap7.client.Client | None) -> None:
    """Fecha a conexão Snap7 sem propagar exceções de desconexão.

    Args:
        client: Client Snap7 a ser encerrado.
    """

    if client is None:
        return

    try:
        if client.get_connected():
            client.disconnect()
    except Exception:
        pass


def ensure_connected(client: snap7.client.Client, conn: PlcConn) -> None:
    """Garante que um client compartilhado esteja conectado.

    Args:
        client: Client Snap7 compartilhado.
        conn: Parâmetros de conexão do PLC.
    """

    if not client.get_connected():
        client.connect(conn.ip, conn.rack, conn.slot, conn.port)



def db_read_chunked(
    client: snap7.client.Client,
    db: int,
    start: int,
    size: int,
    chunk: int = DEFAULT_CHUNK_SIZE,
) -> bytes:
    """Lê um bloco de dados do PLC em múltiplos chunks.

    Args:
        client: Client Snap7 já conectado.
        db: Número da DB.
        start: Offset inicial absoluto dentro da DB.
        size: Quantidade total de bytes a ler.
        chunk: Tamanho máximo de cada leitura individual.

    Returns:
        Bytes lidos do PLC.
    """

    data = bytearray()
    offset = 0

    while offset < size:
        current_size = min(chunk, size - offset)
        data += client.db_read(db, start + offset, current_size)
        offset += current_size

    return bytes(data)



def read_db_bytes_from_client(
    client: snap7.client.Client,
    db: int,
    start: int,
    size: int,
    *,
    chunk: int = DEFAULT_CHUNK_SIZE,
) -> bytes:
    """Lê bytes usando um client compartilhado já conectado.

    Args:
        client: Client Snap7 já conectado.
        db: Número da DB.
        start: Offset inicial absoluto dentro da DB.
        size: Quantidade total de bytes a ler.
        chunk: Tamanho máximo de cada leitura individual.

    Returns:
        Bytes lidos do PLC.
    """

    return db_read_chunked(client, db, start, size, chunk=chunk)



def read_db_bytes(conn: PlcConn, db: int, start: int, size: int) -> bytes:
    """Lê bytes do PLC com conexão temporária.

    Este helper é apropriado para operações manuais ou fallback de UI.
    Para listeners em loop contínuo, prefira ``read_db_bytes_from_client``
    com um client compartilhado para evitar excesso de sessões simultâneas.

    Args:
        conn: Parâmetros de conexão com o PLC.
        db: Número da DB.
        start: Offset inicial absoluto dentro da DB.
        size: Quantidade total de bytes a ler.

    Returns:
        Bytes lidos do PLC.
    """

    client = connect_plc(conn)
    try:
        return read_db_bytes_from_client(client, db, start, size)
    finally:
        disconnect_plc(client)
