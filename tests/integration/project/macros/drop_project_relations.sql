{#-
  Drops what this project builds, by name, and nothing else: the target schema may be
  a person's own personal.<user>. Besides each node that is dbt's __dbt_tmp and
  __dbt_backup intermediates (an incremental model's __dbt_tmp outlives its run, and a
  unit test builds one under its own name) and the hooks' hook_log.
-#}
{% macro drop_project_relations() %}
  {% set names = ['hook_log'] %}
  {% set nodes = graph.nodes.values() | selectattr('resource_type', 'in', ['model', 'seed', 'snapshot']) | list %}
  {% for node in nodes + (graph.unit_tests.values() | list) %}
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
