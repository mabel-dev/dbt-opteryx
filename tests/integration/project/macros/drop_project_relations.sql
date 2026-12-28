{#-
  Drops what this project builds, by name, and nothing else: the target schema may be
  a person's own personal.<user>. Besides each node that is dbt's __dbt_tmp and
  __dbt_backup intermediates (an incremental model's __dbt_tmp outlives its run). Two
  are named here because no node is: the hooks' hook_log, and the intermediate of the
  unit test, which dbt-core 1.10 leaves out of `graph`.
-#}
{% macro drop_project_relations() %}
  {% set names = ['hook_log', 'customers_by_country_counts__dbt_tmp'] %}
  {% set nodes = graph.nodes.values() | selectattr('resource_type', 'in', ['model', 'seed', 'snapshot']) | list %}
  {% for node in nodes %}
    {% if node.package_name == project_name %}
      {% set name = node.get('alias') or node.name %}
      {% do names.extend([name, name ~ '__dbt_tmp', name ~ '__dbt_backup']) %}
    {% endif %}
  {% endfor %}
  {% set schema = api.Relation.create(database=target.database, schema=target.schema) %}
  {% for row in opteryx__list_relations_without_caching(schema).rows %}
    {% if row['name'] in names %}
      {% set relation = api.Relation.create(
          database=target.database, schema=target.schema, identifier=row['name'], type=row['type']) %}
      {% do log("dropping " ~ row['type'] ~ " " ~ relation, info=True) %}
      {% do opteryx__drop_relation(relation) %}
    {% endif %}
  {% endfor %}
{% endmacro %}
