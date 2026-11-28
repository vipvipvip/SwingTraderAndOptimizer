<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('universe_snapshots', function (Blueprint $table) {
            $table->id();
            $table->string('mode', 32);
            $table->date('as_of_date');
            $table->string('source', 32);
            $table->string('symbol', 20);
            $table->decimal('price', 14, 4)->nullable();
            $table->unsignedInteger('rank')->nullable();
            $table->decimal('score', 16, 6)->nullable();
            $table->jsonb('extra')->nullable();
            $table->timestamp('generated_at')->useCurrent();

            $table->unique(['mode', 'as_of_date', 'source', 'symbol'], 'universe_snapshots_unique');
            $table->index(['mode', 'as_of_date'], 'universe_snapshots_mode_date_idx');
            $table->index(['mode', 'source', 'as_of_date'], 'universe_snapshots_mode_source_date_idx');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('universe_snapshots');
    }
};
