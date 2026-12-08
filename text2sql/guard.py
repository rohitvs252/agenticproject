import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError
from sqlglot.optimizer.scope import traverse_scope

class UnsafeSQL(ValueError):
    """Raised when a SQL query is deemed unsafe to run."""


FORBIDDEN_NODES = {
    "Alter",
    "Attach",
    "Call",
    "Command",
    "Commit",
    "Copy",
    "Create",
    "Delete",
    "Detach",
    "Drop",
    "Execute",
    "Grant",
    "Insert",
    "Into",       # SELECT INTO creates a table
    "Lock",       # FOR UPDATE / FOR SHARE
    "Merge",
    "Pragma",
    "Rollback",
    "Set",
    "Transaction",
    "TruncateTable",
    "Update",
    "Use",
    "Vacuum",
}

FORBIDDEN_FUNCTIONS = {
    "pg_sleep",
    "pg_sleep_for",
    "pg_sleep_until",
    "pg_read_file",
    "pg_read_binary_file",
    "pg_terminate_backend",
    "pg_cancel_backend",
    
}

FORBIDDEN_SCHEMAS = {
    "pg_catalog",
    "information_schema",
}


def make_safe(query: str) -> str:
    try:
        statements = [
            statement
            for statement in sqlglot.parse(query, read="postgres")
            if statement is not None
        ]
    except ParseError as error:
        raise UnsafeSQL(f"Failed to parse SQL: {error}") from error

    if len(statements) != 1:
        raise UnsafeSQL(f"Expected exactly one statement, got {len(statements)}")

    root = statements[0]
    
    # Check that the root node is a SELECT or SET OPERATION statement
    if not isinstance(root, (exp.Select, exp.SetOperation)):
        raise UnsafeSQL(
            f"Expected a SELECT or SET OPERATION statement, got {type(root).__name__}"
        )
    
    # Check for forbidden nodes in the AST

    for node in root.walk():
        node_type = type(node).__name__
        if node_type in FORBIDDEN_NODES:
            raise UnsafeSQL(f"Forbidden SQL operation: {node_type}")
        
        # Check for forbidden functions in the AST
        if isinstance(node, exp.Func):
            function_name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if function_name in FORBIDDEN_FUNCTIONS:
                raise UnsafeSQL(f"Forbidden SQL function: {function_name}")
        
        # Check for forbidden schemas in the AST
        if isinstance(node, exp.Table):
            schema_name = node.db.casefold()
            if schema_name in FORBIDDEN_SCHEMAS:
                raise UnsafeSQL(f"Forbidden SQL schema: {schema_name}")
        
    
    

    return root.sql(dialect="postgres")