import pandas as pd
import duckdb
import os
from rdflib import Graph, RDF, RDFS, OWL
from collections import defaultdict


# ---------------------------------------------------
# USER CONFIGURATION
# ---------------------------------------------------

KG_Matrix = "KGM/KGM.xlsx"
DuckDB = "ontop.duckdb"
output_dir = "owl"
data_structure = "raw/*/*/*.csv"
data_format = "csv"  # options: csv,json
ontology_path = "DTM.ttl"


# ---------------------------------------------------
# UTILITIES
# ---------------------------------------------------

sheets = pd.read_excel(KG_Matrix, sheet_name=None)

def explode_multivalue_columns(df, delimiter=","):
    df = df.copy()
    # Identify columns with comma-separated values
    multi_value_cols = [
        col for col in df.columns
        if df[col].dropna().astype(str).str.contains(delimiter).any()
    ]
    
    for col in multi_value_cols:
        df[col] = df[col].astype(str).str.split(delimiter)
    
    if multi_value_cols:
        df = df.explode(multi_value_cols).reset_index(drop=True)
        # Trim whitespace
        for col in multi_value_cols:
            df[col] = df[col].str.strip()
    
    return df


# ---------------------------------------------------
# EXPORT SHEETS
# ---------------------------------------------------

print("\n🔁 Exporting sheets to CSV...")

for sheet_name, df in sheets.items():
    view_name = sheet_name.strip().lower().replace(" ", "_")
    csv_path = os.path.join(output_dir, f"{sheet_name}.csv")
    
    df_clean = df


    # Save normalized CSV
    df_clean.to_csv(csv_path, index=False, sep=';')
    print(f"Sheet '{sheet_name}' exported to '{csv_path}'")


# ---------------------------------------------------
# ONTOLOGY VALIDATION
# ---------------------------------------------------

sheets_dict = pd.read_excel(KG_Matrix, sheet_name=None)

# Build class -> individuals mapping
class_to_individuals = {}
for class_name, df in sheets_dict.items():
    if "Individual" in df.columns:
        individuals = [ind.strip() for ind in df["Individual"].dropna().astype(str).tolist()]
        class_to_individuals[class_name] = individuals

# Load ontology
g = Graph()
g.parse(ontology_path, format="turtle")

# Object Property -> Range Class mapping
object_property_ranges = {}
for s in g.subjects(RDF.type, OWL.ObjectProperty):
    range_class = g.value(s, RDFS.range)
    if range_class:
        prop_name = g.namespace_manager.normalizeUri(s)
        range_name = g.namespace_manager.normalizeUri(range_class)
        object_property_ranges[prop_name] = range_name

# Build class -> all subclasses (recursively)
class_subclasses = defaultdict(set)
for subclass, _, superclass in g.triples((None, RDFS.subClassOf, None)):
    superclass_name = g.namespace_manager.normalizeUri(superclass)
    subclass_name = g.namespace_manager.normalizeUri(subclass)
    class_subclasses[superclass_name].add(subclass_name)

def get_all_subclasses(cls):
    subclasses = set()
    for sub in class_subclasses.get(cls, []):
        subclasses.add(sub)
        subclasses.update(get_all_subclasses(sub))
    return subclasses

print("\n🔍 Validating Property Matrix:\n")

for class_name, df in sheets_dict.items():
    if "Individual" not in df.columns:
        continue

    sheet_errors = []

    for col in df.columns[2:]:
        if col not in object_property_ranges:
            continue

        expected_range_class = object_property_ranges[col]
        range_classes_to_check = {expected_range_class}
        range_classes_to_check.update(get_all_subclasses(expected_range_class))

        valid_individuals = []
        for rc in range_classes_to_check:
            local_name = rc.split(":")[-1]
            valid_individuals.extend(class_to_individuals.get(local_name, []))

        for i, cell in df[col].dropna().items():
            subject = df.at[i, "Individual"].strip()
            values = [v.strip() for v in str(cell).split(",") if v.strip()]
            for value in values:
                if value not in valid_individuals:
                    sheet_errors.append(
                        f"⚠️  [{class_name}] {subject} → {col} → '{value}' is NOT an individual of expected class '{expected_range_class}' (or subclasses)"
                    )

    if sheet_errors:
        print(f"📄 Sheet: {class_name} ❌")
        for err in sheet_errors:
            print("  ", err)
    else:
        print(f"📄 Sheet: {class_name} ✅")


# ---------------------------------------------------
# CREATE VIEWS
# ---------------------------------------------------

con = duckdb.connect(DuckDB)

# Create subclasses view 
con.execute("""
CREATE OR REPLACE VIEW subclasses AS
SELECT
  "Class" AS Class,
  "rdfs:subClassOf" AS rdfs__subClassOf
FROM read_csv_auto(
  'owl/Subclass.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ subclasses view created:")

result = con.execute("SELECT * FROM subclasses LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create  observation view
if data_format == "csv":
    reader = f"read_csv_auto('{data_structure}', AUTO_DETECT=TRUE, FILENAME=TRUE)"
elif data_format == "json":
    reader = f"read_json_auto('{data_structure}', FILENAME=TRUE)"

con.execute(f"""
CREATE OR REPLACE VIEW observation AS
SELECT
    regexp_replace(
        split_part(REPLACE(filename, '\\', '/'), '/', -1),
        '\\.(csv|json)$',
        ''
    ) AS sensor,
    timestamp,
    value
FROM {reader};
""")

print("\n✅ observation view created.")

result = con.execute("SELECT * FROM observation LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create point view 
con.execute("""
CREATE OR REPLACE VIEW point AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "geo:asWKT" AS geo__asWKT
FROM read_csv_auto(
  'owl/Point.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ point view created:")

result = con.execute("SELECT * FROM point LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create heatexchangersystem view 
con.execute("""
CREATE OR REPLACE VIEW heatexchangersystem AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "sosa:hasSubSystem" AS sosa__hasSubSystem,
  "sosa:implements" AS sosa__implements,
  "sosa:isHostedBy" AS sosa__isHostedBy,
  "sosa:isSubSystemOf" AS sosa__isSubSystemOf,
  "sosa:madeExecution" AS sosa__madeExecution
FROM read_csv_auto(
  'owl/HeatExchangerSystem.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ heatexchangersystem view created:")

result = con.execute("SELECT * FROM heatexchangersystem LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create targetproperty view 
con.execute("""
CREATE OR REPLACE VIEW targetproperty AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "dtm:hasTargetValue" AS dtm__hasTargetValue,
  "dtm:hasTolerance" AS dtm__hasTolerance,
  "dtm:isTargetPropertyOf" AS dtm__isTargetPropertyOf,
  "sosa:isObservedBy" AS sosa__isObservedBy,
  "sosa:isPropertyOf" AS sosa__isPropertyOf
FROM read_csv_auto(
  'owl/TargetProperty.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ targetproperty view created:")

result = con.execute("SELECT * FROM targetproperty LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create device view 
con.execute("""
CREATE OR REPLACE VIEW device AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "geo:hasGeometry" AS geo__hasGeometry,
  "sosa:hosts" AS sosa__hosts
FROM read_csv_auto(
  'owl/Device.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ device view created:")

result = con.execute("SELECT * FROM device LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create featureofinterest view 
con.execute("""
CREATE OR REPLACE VIEW featureofinterest AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "sosa:hasProperty" AS sosa__hasProperty
FROM read_csv_auto(
  'owl/FeatureOfInterest.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ featureofinterest view created:")

result = con.execute("SELECT * FROM featureofinterest LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create pumpsystem view 
con.execute("""
CREATE OR REPLACE VIEW pumpsystem AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "sosa:hasSubSystem" AS sosa__hasSubSystem,
  "sosa:implements" AS sosa__implements,
  "sosa:isHostedBy" AS sosa__isHostedBy,
  "sosa:isSubSystemOf" AS sosa__isSubSystemOf,
  "sosa:madeExecution" AS sosa__madeExecution
FROM read_csv_auto(
  'owl/PumpSystem.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ pumpsystem view created:")

result = con.execute("SELECT * FROM pumpsystem LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create processingsystem view 
con.execute("""
CREATE OR REPLACE VIEW processingsystem AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "sosa:hasSubSystem" AS sosa__hasSubSystem,
  "sosa:implements" AS sosa__implements,
  "sosa:isHostedBy" AS sosa__isHostedBy,
  "sosa:isSubSystemOf" AS sosa__isSubSystemOf,
  "sosa:madeExecution" AS sosa__madeExecution
FROM read_csv_auto(
  'owl/ProcessingSystem.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ processingsystem view created:")

result = con.execute("SELECT * FROM processingsystem LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create coolersystem view 
con.execute("""
CREATE OR REPLACE VIEW coolersystem AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "sosa:hasSubSystem" AS sosa__hasSubSystem,
  "sosa:implements" AS sosa__implements,
  "sosa:isHostedBy" AS sosa__isHostedBy,
  "sosa:isSubSystemOf" AS sosa__isSubSystemOf,
  "sosa:madeExecution" AS sosa__madeExecution
FROM read_csv_auto(
  'owl/CoolerSystem.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ coolersystem view created:")

result = con.execute("SELECT * FROM coolersystem LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create platform view 
con.execute("""
CREATE OR REPLACE VIEW platform AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "geo:hasGeometry" AS geo__hasGeometry,
  "sosa:hosts" AS sosa__hosts
FROM read_csv_auto(
  'owl/Platform.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ platform view created:")

result = con.execute("SELECT * FROM platform LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create structure view 
con.execute("""
CREATE OR REPLACE VIEW structure AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "geo:hasGeometry" AS geo__hasGeometry,
  "sosa:hosts" AS sosa__hosts
FROM read_csv_auto(
  'owl/Structure.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ structure view created:")

result = con.execute("SELECT * FROM structure LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create aggregation view 
con.execute("""
CREATE OR REPLACE VIEW aggregation AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "dtm:isAggregationOf" AS dtm__isAggregationOf,
  "sosa:hasSimpleResult" AS sosa__hasSimpleResult,
  "sosa:madeBySystem" AS sosa__madeBySystem,
  "sosa:resultTime" AS sosa__resultTime
FROM read_csv_auto(
  'owl/Aggregation.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ aggregation view created:")

result = con.execute("SELECT * FROM aggregation LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create sensor view 
con.execute("""
CREATE OR REPLACE VIEW sensor AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "dtm:hasAggregation" AS dtm__hasAggregation,
  "dtm:hasTargetProperty" AS dtm__hasTargetProperty,
  "sosa:hasSubSystem" AS sosa__hasSubSystem,
  "sosa:implements" AS sosa__implements,
  "sosa:isHostedBy" AS sosa__isHostedBy,
  "sosa:isSubSystemOf" AS sosa__isSubSystemOf,
  "sosa:madeExecution" AS sosa__madeExecution,
  "sosa:observes" AS sosa__observes
FROM read_csv_auto(
  'owl/Sensor.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ sensor view created:")

result = con.execute("SELECT * FROM sensor LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create procedure view 
con.execute("""
CREATE OR REPLACE VIEW procedure AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "sosa:implementedBy" AS sosa__implementedBy
FROM read_csv_auto(
  'owl/Procedure.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ procedure view created:")

result = con.execute("SELECT * FROM procedure LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))


# Create property view 
con.execute("""
CREATE OR REPLACE VIEW property AS
SELECT
  "Individual" AS Individual,
  "rdf:type" AS rdf__type,
  "qudt:hasUnit" AS qudt__hasUnit,
  "sosa:isObservedBy" AS sosa__isObservedBy,
  "sosa:isPropertyOf" AS sosa__isPropertyOf
FROM read_csv_auto(
  'owl/Property.csv',
  DELIM=';',
  HEADER=TRUE,
  AUTO_DETECT=TRUE
)
""")

print("\n✅ property view created:")

result = con.execute("SELECT * FROM property LIMIT 10")
rows = result.fetchall()
cols = [desc[0] for desc in result.description]
widths = [max(len(str(col)), max(len(str(row[i])) for row in rows)) for i, col in enumerate(cols)]
print("  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)))
for row in rows: print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(cols))))

